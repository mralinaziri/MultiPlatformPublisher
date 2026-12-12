"""Phase-5 real read-only scan on a COPY of the live database.

Never touches the live file: the copy is made with the SQLite backup API. Only
getMe / getChatMember run, through the owner's own proxy from settings.toml.
Nothing here prints a token.
"""

from __future__ import annotations

import dataclasses
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from mpp.app import App  # noqa: E402
from mpp.config import load_config  # noqa: E402
from mpp.cooperation.models import CooperationGroup  # noqa: E402
from mpp.cooperation.watch import MembershipHealthChecker  # noqa: E402

LIVE_ROOT = Path("C:/Users/ali/AppData/Local/MultiPlatformPublisher")
LIVE_DB = LIVE_ROOT / "data" / "mpp.db"


def main() -> int:
    if not LIVE_DB.is_file():
        print("live database not found")
        return 2
    work = Path(tempfile.mkdtemp(prefix="mpp-p5-scan-"))
    copy = work / "data" / "mpp.db"
    copy.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(f"file:{LIVE_DB.as_posix()}?mode=ro", uri=True)
    target = sqlite3.connect(copy.as_posix())
    with target:
        source.backup(target)
    source.close()
    target.close()
    print(f"copy bytes={copy.stat().st_size}")

    base = load_config(path=LIVE_ROOT / "config" / "settings.toml", root=LIVE_ROOT)
    config = dataclasses.replace(
        base,
        root=work,
        data_dir=work / "data",
        db=dataclasses.replace(base.db, url=f"sqlite:///{copy.as_posix()}"),
        backup=dataclasses.replace(base.backup, dir=work / "backups"),
        logging=dataclasses.replace(base.logging, dir=work / "logs"),
        security=dataclasses.replace(
            base.security,
            master_key_path=LIVE_ROOT / "data" / "keys" / "master.key",
        ),
        mock=dataclasses.replace(base.mock, enabled=False),
    )
    app = App(config, configure_logs=False)
    try:
        app.cooperation.set_setting("domain_invite_only", True, actor="phase5-scan")
        with app.db.session() as session:
            groups = (
                session.query(CooperationGroup)
                .filter(CooperationGroup.deleted_at.is_(None))
                .filter(CooperationGroup.enabled.is_(True))
                .filter(CooperationGroup.invite_link.isnot(None))
                .filter(CooperationGroup.invite_link != "")
                .order_by(CooperationGroup.id)
                .all()
            )
            ids = [int(group.id) for group in groups]
        print(f"scope groups={len(ids)}")
        checker = MembershipHealthChecker(app.cooperation, app.cooperation.matrix)
        summary = checker.run(
            groups=ids, bot_scope="all", budget_per_minute=60, source="phase5-live"
        )
        print(
            "scan:"
            f" groups={summary['groups']}"
            f" bots={summary['bots']}"
            f" checks={summary['checks']}"
            f" spacing={summary['spacing_seconds']}s"
            f" stopped={summary['stopped']}"
            f" retry_after={summary['retry_after']}"
            f" cells={json.dumps(summary['cells_by_status'], ensure_ascii=False)}"
            f" errors={json.dumps(summary['errors'], ensure_ascii=False)}"
        )
        from mpp.cooperation.models import BotGroupMembership, CooperationBot

        rows = []
        with app.db.session() as session:
            names = {
                int(bot.id): (bot.username or "", bot.token_state or "")
                for bot in session.query(CooperationBot).all()
            }
            cells_by_group: dict[int, list] = {}
            for cell in session.query(BotGroupMembership).filter(
                BotGroupMembership.group_id.in_(ids or [0])
            ).order_by(BotGroupMembership.group_id, BotGroupMembership.bot_id).all():
                cells_by_group.setdefault(int(cell.group_id), []).append(cell)
            for group in session.query(CooperationGroup).filter(
                CooperationGroup.id.in_(ids or [0])
            ).order_by(CooperationGroup.id).all():
                cells = [
                    {
                        "bot": int(cell.bot_id),
                        "bot_name": names.get(int(cell.bot_id), ("", ""))[0],
                        "token_state": names.get(int(cell.bot_id), ("", ""))[1],
                        "status": cell.status,
                        "error_code": cell.error_code or "",
                        "error": (cell.last_error or "")[:120],
                        "attempts": int(cell.attempt_count or 0),
                        "checked_at": cell.checked_at.isoformat()
                        if cell.checked_at else "",
                    }
                    for cell in cells_by_group.get(int(group.id), [])
                ]
                rows.append(
                    {
                        "id": int(group.id),
                        "title": group.title or "",
                        "external_id": group.external_id or "",
                        "id_kind": group.id_kind or "",
                        "group_status": group.status,
                        "invite_link": bool((group.invite_link or "").strip()),
                        "cells": cells,
                    }
                )
        out = work / "scan.json"
        out.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"rows_file={out}")
        for row in rows:
            cells = " ".join(
                f"{cell['bot']}:{cell['status']}[{cell['error_code']}]"
                for cell in row["cells"]
            )
            print(f"group {row['id']} kind={row['id_kind']} status={row['group_status']} {cells}")
        # Keep the temp folder for the report writer; print its path.
        print(f"work={work}")
        return 0
    finally:
        app.close()


if __name__ == "__main__":
    raise SystemExit(main())
