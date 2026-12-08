"""명령줄: analyze(판정), add(보관소에 외부 사진·가짜 등록), verify-ledger(접수 기록 검증)."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import archive as arch, ledger, pipeline, report


def _dt(s: str | None) -> datetime | None:
    if not s:
        return None
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="anchorshot3")
    sub = ap.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("analyze", help="사진을 판정한다")
    a.add_argument("files", nargs="+")
    a.add_argument("--archive", default="archive_data")
    a.add_argument("--via", default="upload", choices=sorted(pipeline.VIA))
    a.add_argument("--received-at")
    a.add_argument("--event-time")
    a.add_argument("--event-id")
    a.add_argument("--reporter")
    a.add_argument("--source-url")
    a.add_argument("--no-store", action="store_true", help="판정만 하고 보관소에 넣지 않는다")
    a.add_argument("--no-reverse", action="store_true")
    a.add_argument("--json", action="store_true")
    a.add_argument("--out", help="보고서를 이 폴더에 저장")

    b = sub.add_parser("add", help="보관소에 외부 공개 사진이나 가짜를 등록한다")
    b.add_argument("files", nargs="+")
    b.add_argument("--archive", default="archive_data")
    b.add_argument("--kind", choices=["external", "fake"], required=True)
    b.add_argument("--first-seen", required=True, help="외부 게시 시각 또는 가짜 판정 시각(ISO)")
    b.add_argument("--source")
    b.add_argument("--label")
    b.add_argument("--fingerprint-only", action="store_true", help="이미지는 저장하지 않고 지문·특징만")

    v = sub.add_parser("verify-ledger")
    v.add_argument("--archive", default="archive_data")

    args = ap.parse_args(argv)
    if args.cmd == "analyze":
        for fp in args.files:
            data = Path(fp).read_bytes()
            r = pipeline.analyze(data, filename=Path(fp).name, received_at=_dt(args.received_at),
                                 received_via=args.via, event_time=_dt(args.event_time), event_id=args.event_id,
                                 reporter=args.reporter, source_url=args.source_url, archive_root=args.archive,
                                 add_to_archive=not args.no_store, use_reverse=not args.no_reverse)
            text = json.dumps(r, ensure_ascii=False, indent=2, default=str) if args.json else report.to_markdown(r)
            if args.out:
                o = Path(args.out)
                o.mkdir(parents=True, exist_ok=True)
                (o / (Path(fp).stem + (".json" if args.json else ".md"))).write_text(text, encoding="utf-8")
            sys.stdout.buffer.write((text + "\n").encode("utf-8"))
    elif args.cmd == "add":
        a_ = arch.Archive(args.archive)
        try:
            for fp in args.files:
                pid = a_.add(Path(fp).read_bytes(), kind=args.kind, first_seen=_dt(args.first_seen).isoformat(),
                             source=args.source, label=args.label, store_file=not args.fingerprint_only)
                sys.stdout.buffer.write(f"#{pid} {fp}\n".encode("utf-8"))
        finally:
            a_.close()
    elif args.cmd == "verify-ledger":
        ok = ledger.verify(Path(args.archive) / "ledger.jsonl")
        sys.stdout.buffer.write(("접수 기록 정상\n" if ok else "접수 기록이 바뀌었습니다\n").encode("utf-8"))
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
