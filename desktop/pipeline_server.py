"""Standalone asyncio pipeline — serves state over WebSocket for Electron UI."""
import asyncio
import io
import json
import subprocess
import threading
import time
import wave
from pathlib import Path

import numpy as np
import sounddevice as sd
from anthropic import AsyncAnthropic
from openai import AsyncOpenAI
from websockets.asyncio.server import ServerConnection, serve as ws_serve

from settings import Config

WS_PORT = 7788
SAMPLE_RATE = 16_000
CHUNK_SAMPLES = 1_024
ENERGY_THRESHOLD = 0.008
SILENCE_CHUNKS = 22
WAKE_PHRASES = ("hey claude", "hey, claude", "ok claude", "okay claude",
                "hello claude", "hello, claude", "hi claude", "hi, claude")
SESSION_WINDOW = 60.0

_clients: set[ServerConnection] = set()

_SYSTEM = """You are a voice coding assistant. Keep all responses to 1-2 short spoken sentences.
No markdown, no code blocks. When you write or edit a file say "Done, I wrote [what] to [file]".
Be direct and concise.

Decision rule — choose ONE path per command:
• Simple (read file, run tests, quick single-file edit, any question): handle directly with tools.
• Complex (refactor, add feature, multi-file change, create module, write tests for a whole module):
  call delegate_to_crew with a full task description, then say exactly:
  "On it — I've handed that to the crew, I'll let you know when it's done." """

# Fast conversational front-desk: greetings / small-talk get a quick spoken
# reply without paying for the full coding agent. The model emits this exact
# sentinel when the message is really a coding/project task to hand off instead.
_CODE_SENTINEL = "__CODE__"
_CHAT_SYSTEM = (
    "You are a warm, friendly voice assistant. The user is talking to you out loud. "
    "If their message is casual conversation — a greeting, thanks, how-are-you, or "
    "general chit-chat — reply in ONE short, natural spoken sentence. No markdown. "
    "If instead it is a coding or project task that needs reading files, editing code, "
    f"running commands, or working in their repository, reply with exactly {_CODE_SENTINEL} "
    f"and nothing else. When unsure, reply {_CODE_SENTINEL}."
)

_TOOLS = [
    {"name": "read_file",      "description": "Read a file.",               "input_schema": {"type": "object", "properties": {"path": {"type": "string"}},                                                    "required": ["path"]}},
    {"name": "write_file",     "description": "Write content to a file.",   "input_schema": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}},                     "required": ["path", "content"]}},
    {"name": "list_directory", "description": "List directory contents.",   "input_schema": {"type": "object", "properties": {"path": {"type": "string", "default": "."}}}},
    {"name": "search_code",    "description": "Search files for pattern.",  "input_schema": {"type": "object", "properties": {"pattern": {"type": "string"}, "glob": {"type": "string", "default": "**/*.py"}}, "required": ["pattern"]}},
    {"name": "run_command",    "description": "Run a shell command.",        "input_schema": {"type": "object", "properties": {"command": {"type": "string"}},                                                 "required": ["command"]}},
    {
        "name": "delegate_to_crew",
        "description": (
            "Hand a complex multi-step coding task to a specialist AI crew (Planner + Developer). "
            "Use for: refactoring, adding features, creating modules, multi-file fixes, writing test suites. "
            "Do NOT use for simple lookups, single commands, or quick single-file edits."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": "Complete description of the task to implement."}
            },
            "required": ["task"],
        },
    },
]


async def _broadcast(payload: dict) -> None:
    if not _clients:
        return
    msg = json.dumps(payload)
    await asyncio.gather(*[c.send(msg) for c in list(_clients)], return_exceptions=True)


async def _broadcast_state(state: str) -> None:
    await _broadcast({"type": "state", "state": state})


async def _broadcast_log(level: str, text: str) -> None:
    await _broadcast({"type": "log", "ts": time.time(), "level": level, "text": text})


async def _ws_handler(ws: ServerConnection) -> None:
    _clients.add(ws)
    print(f"[ws] client connected ({len(_clients)})")
    try:
        await ws.send(json.dumps({
            "type": "config",
            "working_dir": str(Config.WORKING_DIR),
            "session_window": SESSION_WINDOW,
            "energy_threshold": ENERGY_THRESHOLD,
            "wake_phrases": list(WAKE_PHRASES),
            "ws_port": WS_PORT,
        }))
        await ws.wait_closed()
    finally:
        _clients.discard(ws)
        print(f"[ws] client disconnected ({len(_clients)})")


def _extract_command(transcript: str) -> str:
    for phrase in WAKE_PHRASES:
        idx = transcript.lower().find(phrase)
        if idx != -1:
            after = transcript[idx + len(phrase):].strip(" ,.")
            if after:
                return after
    return transcript


class Pipeline:
    def __init__(self) -> None:
        self._running = True
        self._stop_ev = threading.Event()
        self._last_activation = 0.0
        self._wd = Path(Config.WORKING_DIR).resolve()

    async def run(self) -> None:
        ak = Config.CLAUDE_API_KEY if Config.CLAUDE_API_KEY not in ("", ".") else Config.ANTHROPIC_API_KEY
        ok = Config.OPENAI_API_KEY
        print(f"[pipeline] Anthropic key : {'ok' if ak and ak not in ('sk-ant-...', '.', '') else 'MISSING'}")
        print(f"[pipeline] OpenAI key    : {'ok' if ok and ok not in ('sk-...', '') else 'MISSING — Whisper/TTS disabled'}")
        print(f"[pipeline] Working dir   : {self._wd}")
        print(f"[pipeline] WebSocket     : ws://localhost:{WS_PORT}")
        print("[pipeline] Listening for microphone...")

        self._ok = ok                          # stored so _run_crew can build clients
        openai = AsyncOpenAI(api_key=ok)
        claude = AsyncAnthropic(api_key=ak)

        while self._running:
            await _broadcast_state("standby")
            self._stop_ev.clear()

            audio = await asyncio.get_running_loop().run_in_executor(None, self._capture)
            if audio is None or len(audio) < SAMPLE_RATE * 0.25:
                continue

            await _broadcast_state("processing")
            dur = len(audio) / SAMPLE_RATE
            print(f"[pipeline] captured {dur:.1f}s → transcribing...")
            await _broadcast_log("info", f"captured {dur:.1f}s — transcribing…")
            transcript = await self._stt(openai, audio)
            print(f"[pipeline] transcript: {transcript!r}")
            if not transcript:
                continue

            text = transcript.lower()
            if any(p in text for p in WAKE_PHRASES):
                self._last_activation = time.monotonic()
            elif time.monotonic() - self._last_activation > SESSION_WINDOW:
                continue

            await _broadcast_log("transcript", transcript)
            await _broadcast_state("listening")
            command = _extract_command(transcript)
            await asyncio.sleep(0.08)

            await _broadcast_state("processing")
            response = await self._small_talk(openai, command)
            if response is None:                       # not chit-chat → coding agent
                response = await self._ask_claude(claude, command)
            print(f"[pipeline] response: {response!r}")

            if response:
                await _broadcast_log("response", response)
                await _broadcast_state("speaking")
                await asyncio.get_running_loop().run_in_executor(
                    None, self._speak_sync, openai, response
                )

    # ── audio capture ──────────────────────────────────────────────────────────

    def _capture(self) -> np.ndarray | None:
        chunks: list[np.ndarray] = []
        silence = [0]
        active = [False]
        done = threading.Event()

        def cb(indata, _frames, _t, _status):
            energy = float(np.sqrt(np.mean(indata.astype(np.float32) ** 2)))
            if energy > ENERGY_THRESHOLD:
                active[0] = True
                silence[0] = 0
            elif active[0]:
                silence[0] += 1
                if silence[0] >= SILENCE_CHUNKS:
                    done.set()
                    return
            if active[0]:
                chunks.append(indata.copy().flatten().astype(np.float32))

        with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                            blocksize=CHUNK_SAMPLES, callback=cb):
            while not done.is_set() and not self._stop_ev.is_set():
                done.wait(timeout=1.0)

        return np.concatenate(chunks) if chunks and self._running else None

    # ── STT ────────────────────────────────────────────────────────────────────

    async def _stt(self, client: AsyncOpenAI, audio: np.ndarray) -> str:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes((audio * 32_767).astype(np.int16).tobytes())
        buf.seek(0)
        buf.name = "audio.wav"
        try:
            r = await client.audio.transcriptions.create(
                model="whisper-1", file=buf, language="en",
                prompt="The user is talking to a voice assistant named Claude.")
            return r.text.strip()
        except Exception as e:
            print(f"[pipeline] STT error: {e}")
            return ""

    # ── LLM ────────────────────────────────────────────────────────────────────

    async def _small_talk(self, client: AsyncOpenAI, command: str) -> str | None:
        """Fast conversational reply for greetings/small-talk.

        Returns a short spoken reply, or None when the message is an actual
        coding/project task that should be routed to the coding agent.
        """
        try:
            resp = await client.chat.completions.create(
                model="gpt-4o-mini",
                max_tokens=60,
                temperature=0.6,
                messages=[
                    {"role": "system", "content": _CHAT_SYSTEM},
                    {"role": "user", "content": command},
                ],
            )
            reply = (resp.choices[0].message.content or "").strip()
        except Exception as e:
            print(f"[pipeline] small-talk error: {e}")
            return None                                # on error, fall through to coding agent
        if not reply or _CODE_SENTINEL in reply:
            return None
        return reply

    async def _ask_claude(self, client: AsyncAnthropic, command: str) -> str:
        messages: list = [{"role": "user", "content": command}]
        for _ in range(6):
            try:
                resp = await client.messages.create(
                    model="claude-sonnet-4-6", max_tokens=450,
                    system=_SYSTEM, tools=_TOOLS, messages=messages,
                )
            except Exception as e:
                return f"Error: {e}"

            if resp.stop_reason != "tool_use":
                return next((b.text for b in resp.content if hasattr(b, "text")), "")

            results = []
            crew_task: str | None = None
            for block in resp.content:
                if block.type == "tool_use":
                    if block.name == "delegate_to_crew":
                        crew_task = block.input.get("task", "")
                        results.append({"type": "tool_result", "tool_use_id": block.id,
                                        "content": "Crew task scheduled."})
                    else:
                        results.append({"type": "tool_result", "tool_use_id": block.id,
                                        "content": self._run_tool(block.name, block.input)})

            if crew_task:
                asyncio.get_running_loop().create_task(self._run_crew(crew_task))

            messages += [{"role": "assistant", "content": resp.content},
                         {"role": "user",      "content": results}]
        return "Done."

    async def _run_crew(self, task: str) -> None:
        """Run a CrewAI crew in a thread, streaming progress via WebSocket logs."""
        loop = asyncio.get_running_loop()
        await _broadcast_log("info", f"[crew] starting — {task[:80]}")

        def _crew_sync() -> str:
            from desktop.crew_agent import make_crew

            def _sync_log(level: str, text: str) -> None:
                asyncio.run_coroutine_threadsafe(_broadcast_log(level, text), loop)

            crew = make_crew(task, self._wd, _sync_log)
            result = crew.kickoff()
            return str(getattr(result, "raw", result)).strip()

        def _speak(text: str) -> None:
            from openai import AsyncOpenAI as _AO
            self._speak_sync(_AO(api_key=self._ok), text)

        try:
            result = await loop.run_in_executor(None, _crew_sync)
            summary = result[:220] if result else "task complete"
            await _broadcast_log("response", f"[crew] done — {summary}")
            await loop.run_in_executor(None, _speak, f"Done. {summary}")
        except Exception as exc:
            msg = str(exc)[:120]
            await _broadcast_log("error", f"[crew] failed — {msg}")
            await loop.run_in_executor(None, _speak, "The crew ran into a problem — check the logs.")

    def _run_tool(self, name: str, args: dict) -> str:
        try:
            match name:
                case "read_file":
                    return (self._wd / args["path"]).read_text(encoding="utf-8")
                case "write_file":
                    p = self._wd / args["path"]
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text(args["content"], encoding="utf-8")
                    return f"Written {args['path']}"
                case "list_directory":
                    p = self._wd / args.get("path", ".")
                    return "\n".join(e.name + ("/" if e.is_dir() else "") for e in sorted(p.iterdir()))
                case "search_code":
                    r = subprocess.run(
                        ["rg", args["pattern"], "--glob", args.get("glob", "**/*.py"), "-n", "--max-count=15"],
                        capture_output=True, text=True, cwd=self._wd, timeout=10)
                    return r.stdout or "No matches."
                case "run_command":
                    r = subprocess.run(args["command"], shell=True, capture_output=True,
                                       text=True, cwd=self._wd, timeout=30)
                    return (r.stdout + r.stderr)[:1500] or f"exit {r.returncode}"
        except Exception as e:
            return f"Error: {e}"
        return "Unknown tool."

    # ── TTS ────────────────────────────────────────────────────────────────────

    def _speak_sync(self, client: AsyncOpenAI, text: str) -> None:
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(self._speak_async(client, text))
        finally:
            loop.close()

    async def _speak_async(self, client: AsyncOpenAI, text: str) -> None:
        try:
            resp = await client.audio.speech.create(
                model="gpt-4o-mini-tts", voice="shimmer", input=text,
                instructions="Speak in a warm, friendly, natural conversational tone.",
                response_format="pcm")
            pcm = np.frombuffer(resp.content, dtype=np.int16).astype(np.float32) / 32_768.0
            sd.play(pcm, samplerate=24_000)
            sd.wait()
        except Exception as e:
            print(f"[pipeline] TTS error: {e}")


async def _main() -> None:
    loop = asyncio.get_event_loop()
    _original_exc_handler = loop.get_exception_handler()

    def _exc_handler(lp, ctx):
        exc = ctx.get("exception")
        if isinstance(exc, (EOFError, OSError)):
            return  # benign: browser/Vite HTTP probe on the WS port
        (_original_exc_handler or lp.default_exception_handler)(ctx)

    loop.set_exception_handler(_exc_handler)

    pipeline = Pipeline()
    async with ws_serve(_ws_handler, "localhost", WS_PORT):
        print(f"[ws] server ready on ws://localhost:{WS_PORT}")
        await pipeline.run()


if __name__ == "__main__":
    asyncio.run(_main())
