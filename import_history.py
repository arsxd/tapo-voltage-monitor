"""Import a Tapo export locally. Preview by default. Supply --apply to write."""
import argparse
import csv
import math
import time
from datetime import datetime
from pathlib import Path
from common import load_config
from plug_history import save


def records(path, sheet):
    if path.suffix.lower()==".csv":
        with path.open(encoding="utf-8-sig", newline="") as f:
            yield from csv.reader(f)
    else:
        from openpyxl import load_workbook
        book = load_workbook(path, read_only=True, data_only=True, keep_links=False)
        try:
            if not sheet:
                raise ValueError("Choose --sheet from "+", ".join(book.sheetnames))
            yield from book[sheet].values
        finally:
            book.close()


def decode(rows, kind, time_col, value_col, skip, fmt, now):
    step = 300 if kind=="W" else 3600
    entries = {}
    for i,row in enumerate(rows,1):
        if i<=skip or not any(c is not None and c!="" for c in row):
            continue
        try:
            when,raw = row[time_col-1], row[value_col-1]
            if raw in (None, "", "-", "--", -1, "-1"):
                continue
            if isinstance(when,str):
                when = datetime.strptime(when.strip(),fmt) if fmt else datetime.fromisoformat(when.strip())
            if not isinstance(when,datetime):
                raise ValueError()
            stamp = int(when.timestamp())
            local = datetime.fromtimestamp(stamp)
            value = float(raw)*(1000 if kind=="kWh" else 1)
            if local.second or local.minute % (step//60) or not math.isfinite(value) or value<0:
                raise ValueError()
            if stamp+step>now:
                continue
            if stamp in entries and entries[stamp]!=value:
                raise ValueError()
            entries[stamp] = value
        except (IndexError,ValueError,TypeError) as exc:
            raise ValueError(f"Check row {i}, timestamp, unit and column numbers. Nothing imported.") from exc
    return [(step,t,v) for t,v in sorted(entries.items())]


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file",type=Path)
    parser.add_argument("--sheet")
    parser.add_argument("--plug",choices=list(load_config()["plugs"]),required=True)
    parser.add_argument("--unit",choices=["W","Wh","kWh"],required=True,
                        help="5-minute power in W or hourly energy in Wh or kWh")
    parser.add_argument("--time-col",type=int,default=1)
    parser.add_argument("--value-col",type=int,default=2)
    parser.add_argument("--skip",type=int,default=1)
    parser.add_argument("--format",help="Timestamp format, default ISO or Excel datetime")
    parser.add_argument("--apply",action="store_true")
    args=parser.parse_args()
    if min(args.time_col,args.value_col)<1 or args.skip<0:
        parser.error("Columns start at 1. Skip must be nonnegative.")
    try:
        rows=decode(records(args.file,args.sheet),args.unit,args.time_col,args.value_col,
                    args.skip,args.format,time.time())
    except (ValueError,KeyError,OSError) as exc:
        parser.error(str(exc))
    if not rows:
        parser.error("No complete intervals found")
    print(len(rows),"intervals",datetime.fromtimestamp(rows[0][1]),"through",datetime.fromtimestamp(rows[-1][1]))
    if args.apply:
        save(args.plug,rows,"export")
        print("Imported. Direct plug data takes priority.")
    else:
        print("Preview only. Check the dates and units before using --apply.")
