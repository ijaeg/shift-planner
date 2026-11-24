"""WP-03 smoke test: clicks through S-1, S-2 and S-4 to the end.

Run with:  uv run python spikes/ux_dummy/smoke_paths.py

Uses streamlit.testing.v1.AppTest to drive spikes/ux_dummy/app.py headlessly.
Asserts no exception is raised anywhere along the way and that every path
ends with the rota published. S-1 additionally exercises one Reject before
the final Confirm, per the WP-03 instructions.
"""

from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest

APP_PATH = str(Path(__file__).resolve().parent / "app.py")


def _fresh() -> AppTest:
    at = AppTest.from_file(APP_PATH)
    at.run()
    assert not at.exception, f"exception on initial run: {at.exception}"
    return at


def _click(at: AppTest, key: str) -> AppTest:
    at.button(key=key).click().run()
    assert not at.exception, f"exception after clicking {key!r}: {at.exception}"
    return at


def _select_scenario(at: AppTest, label: str) -> AppTest:
    at.sidebar.radio[0].set_value(label).run()
    assert not at.exception, f"exception selecting scenario {label!r}: {at.exception}"
    return at


def run_s1() -> None:
    at = _fresh()
    _click(at, "s1_1")  # "Plan week 50. Saturday wedding ..."
    _click(at, "s1_2")  # "18:00 to 02:00."
    assert at.session_state["step"] == "pending"

    # One Reject before the final Confirm (WP-03 Part 3 requirement).
    _click(at, "reject_pending")
    assert at.session_state["step"] == "rejected"
    assert at.session_state["displayed"]["rota_status"] is None

    _click(at, "s1_3")  # "Propose it again."
    assert at.session_state["step"] == "pending"

    _click(at, "confirm_pending")
    assert at.session_state["step"] == "published"
    assert at.session_state["displayed"]["rota_status"] == "published"
    print("S-1: OK (published after one reject + confirm)")


def run_s2() -> None:
    at = _fresh()
    _select_scenario(at, "S-2 Absence")
    assert at.session_state["scenario"] == "s2"
    assert at.session_state["displayed"]["rota_status"] == "published"

    _click(at, "s2_1")  # "<sick cook> is sick on Friday."
    assert at.session_state["step"] == "await_accept"

    _click(at, "s2_top")  # "<top candidate> accepted."
    assert at.session_state["step"] == "pending"

    _click(at, "confirm_pending")
    assert at.session_state["step"] == "published"
    assert at.session_state["displayed"]["rota_status"] == "published"
    assert at.session_state["displayed"]["version"] == 2
    print("S-2: OK (published v2)")


def run_s4() -> None:
    at = _fresh()
    _select_scenario(at, "S-4 Infeasible plan")
    assert at.session_state["scenario"] == "s4"
    assert at.session_state["displayed"]["rota_status"] == "published"

    _click(at, "s4_1")  # "Put <service lead> on the Sunday opening shift ..."
    assert at.session_state["step"] == "await_wayout"
    assert at.session_state["session_conflicts"], "expected a session conflict warning"

    _click(at, "s4_ext")  # "Book external event lead for Saturday."
    assert at.session_state["step"] == "pending"

    _click(at, "confirm_pending")
    assert at.session_state["step"] == "published"
    assert at.session_state["displayed"]["rota_status"] == "published"
    assert at.session_state["displayed"]["version"] == 2
    print("S-4: OK (published v2, external way out)")


def main() -> None:
    run_s1()
    run_s2()
    run_s4()
    print("\nAll three click paths completed without exceptions.")


if __name__ == "__main__":
    main()
