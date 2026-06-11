from pathlib import Path

from contexthub.service import EMBED_LABEL, WATCH_LABEL, build_plists


def test_build_plists():
    plists = build_plists("/venv/bin/contexthub", Path("/logs"))
    watch, embed = plists[WATCH_LABEL], plists[EMBED_LABEL]

    assert watch["ProgramArguments"] == ["/venv/bin/contexthub", "watch"]
    assert watch["KeepAlive"] is True
    assert watch["RunAtLoad"] is True
    assert "StartInterval" not in watch

    assert embed["ProgramArguments"] == ["/venv/bin/contexthub", "refresh"]
    assert embed["StartInterval"] == 3600
    assert "KeepAlive" not in embed

    for plist in plists.values():
        assert plist["StandardOutPath"].startswith("/logs/")
