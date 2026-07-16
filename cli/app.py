"""devinci TUI landing page — k9s-style splash screen with keyboard navigation.

Entry point for the ``devinci`` console command (see ``[project.scripts]``).
"""

from dataclasses import dataclass
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Center
from textual.screen import Screen
from textual.widgets import Footer, OptionList, Static
from textual.widgets.option_list import Option
from cli.art import DEVINCI_LOGO, TAGLINE, VITRUVIAN_MAN


__all__ = ["DevinciApp", "MENU_ITEMS", "MenuItem", "main"]


@dataclass(frozen=True)
class MenuItem:
    """One navigable entry on the landing page."""

    key: str
    label: str
    screen_id: str
    description: str


MENU_ITEMS: tuple[MenuItem, ...] = (
    MenuItem("r", "Run Flow", "run-flow", "Run the orchestration flow on a task"),
    MenuItem("a", "Agents", "agents", "Browse configured agents"),
    MenuItem("f", "Flows", "flows", "Inspect available flows"),
)


class SectionScreen(Screen):
    """Placeholder detail screen for a menu section."""

    BINDINGS = [Binding("escape", "app.pop_screen", "Back")]

    def __init__(self, item: MenuItem) -> None:
        super().__init__(id=item.screen_id)
        self._item = item

    def compose(self) -> ComposeResult:
        with Center():
            yield Static(DEVINCI_LOGO, id="logo")
        with Center():
            yield Static(
                f"{self._item.label} — {self._item.description}\n\n(coming soon)",
                id="section-body",
            )
        yield Footer()


class NavigableMenu(OptionList):
    """OptionList with vim-style j/k navigation on top of arrow keys."""

    BINDINGS = [
        Binding("j", "cursor_down", "Down", show=False),
        Binding("k", "cursor_up", "Up", show=False),
    ]


class HomeScreen(Screen):
    """Landing page: logo, Vitruvian Man, and the section menu."""

    BINDINGS = [
        Binding(item.key, f"open('{item.screen_id}')", item.label) for item in MENU_ITEMS
    ]

    def compose(self) -> ComposeResult:
        with Center():
            yield Static(DEVINCI_LOGO, id="logo")
        with Center():
            yield Static(VITRUVIAN_MAN, id="portrait")
        with Center():
            yield Static(TAGLINE, id="tagline")
        with Center():
            yield NavigableMenu(
                *[Option(f" <{item.key}>  {item.label}", id=item.screen_id) for item in MENU_ITEMS],
                id="menu",
            )
        yield Footer()

    def on_mount(self) -> None:
        menu = self.query_one("#menu", OptionList)
        menu.highlighted = 0
        menu.focus()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option.id is not None:
            self.action_open(event.option.id)

    def action_open(self, screen_id: str) -> None:
        item = next(i for i in MENU_ITEMS if i.screen_id == screen_id)
        self.app.push_screen(SectionScreen(item))


class DevinciApp(App[None]):
    """k9s-style terminal UI for devinci."""

    TITLE = "devinci"
    BINDINGS = [Binding("q", "quit", "Quit")]

    CSS = """
    Screen {
        align: center middle;
    }
    #logo {
        color: #d4a017;
        text-style: bold;
        width: auto;
        margin-bottom: 1;
    }
    #portrait {
        color: #c9a227;
        width: auto;
    }
    #tagline {
        color: $text-muted;
        text-style: italic;
        width: auto;
        margin: 1 0;
    }
    #menu {
        width: 36;
        height: auto;
        border: round #4a4a4a;
        background: transparent;
    }
    #menu > .option-list--option-highlighted {
        color: #d4a017;
        text-style: bold;
    }
    #section-body {
        width: auto;
        margin-top: 2;
        color: $text;
    }
    """

    def get_default_screen(self) -> HomeScreen:
        return HomeScreen(id="home")


def main() -> None:
    """Console entry point for the ``devinci`` command."""
    DevinciApp().run()


if __name__ == "__main__":
    main()
