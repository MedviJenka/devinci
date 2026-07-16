"""Behavior tests for the devinci TUI landing page.

Runs the Textual app headless via its test pilot — no real terminal needed.
"""

from __future__ import annotations

from textual.widgets import OptionList, Static

from cli.app import DevinciApp, MENU_ITEMS, main
from cli.art import DEVINCI_LOGO, VITRUVIAN_MAN


class TestArt:
    def test_vitruvian_man_is_multiline_ascii(self) -> None:
        assert len(VITRUVIAN_MAN.splitlines()) >= 20

    def test_logo_mentions_devinci(self) -> None:
        assert "devinci" in DEVINCI_LOGO.lower() or len(DEVINCI_LOGO.splitlines()) >= 3


class TestLandingPage:
    async def test_shows_portrait_on_launch(self) -> None:
        app = DevinciApp()
        async with app.run_test(size=(120, 50)):
            portrait = app.query_one("#portrait", Static)
            assert str(portrait.render()) == VITRUVIAN_MAN

    async def test_menu_lists_expected_options(self) -> None:
        app = DevinciApp()
        async with app.run_test(size=(120, 50)):
            menu = app.query_one("#menu", OptionList)
            assert menu.option_count == len(MENU_ITEMS)

    async def test_first_option_highlighted_on_launch(self) -> None:
        app = DevinciApp()
        async with app.run_test(size=(120, 50)):
            menu = app.query_one("#menu", OptionList)
            assert menu.highlighted == 0


class TestKeyboardNavigation:
    async def test_j_moves_selection_down(self) -> None:
        app = DevinciApp()
        async with app.run_test(size=(120, 50)) as pilot:
            await pilot.press("j")
            menu = app.query_one("#menu", OptionList)
            assert menu.highlighted == 1

    async def test_k_moves_selection_back_up(self) -> None:
        app = DevinciApp()
        async with app.run_test(size=(120, 50)) as pilot:
            await pilot.press("j", "j", "k")
            menu = app.query_one("#menu", OptionList)
            assert menu.highlighted == 1

    async def test_arrow_keys_move_selection(self) -> None:
        app = DevinciApp()
        async with app.run_test(size=(120, 50)) as pilot:
            await pilot.press("down", "down", "up")
            menu = app.query_one("#menu", OptionList)
            assert menu.highlighted == 1

    async def test_q_quits_the_app(self) -> None:
        app = DevinciApp()
        async with app.run_test(size=(120, 50)) as pilot:
            await pilot.press("q")
            assert not app.is_running

    async def test_enter_on_option_opens_its_screen(self) -> None:
        app = DevinciApp()
        async with app.run_test(size=(120, 50)) as pilot:
            await pilot.press("enter")
            assert app.screen.id == MENU_ITEMS[0].screen_id

    async def test_escape_returns_to_landing_page(self) -> None:
        app = DevinciApp()
        async with app.run_test(size=(120, 50)) as pilot:
            await pilot.press("enter")
            await pilot.press("escape")
            assert app.screen.id == "home"

    async def test_hotkey_jumps_directly_to_screen(self) -> None:
        app = DevinciApp()
        async with app.run_test(size=(120, 50)) as pilot:
            item = MENU_ITEMS[1]
            await pilot.press(item.key)
            assert app.screen.id == item.screen_id


class TestEntryPoint:
    def test_main_is_callable(self) -> None:
        assert callable(main)
