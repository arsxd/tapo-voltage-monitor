# P110 history on the Mac

Run Start Tapo Monitor.command normally. At startup the monitor asks the plug for the last 24 hours of five-minute power readings and the current and previous six calendar days of hourly energy. It checks again every five minutes and after logging gaps. The plug and Mac should be set to the same time zone. History availability depends on the plug. The portal still needs the Mac running.

Choose **24h** or **7d** on the Power chart. Expand **Plug history** for the time and amount of the correction. Dashed blue points mark plug readings in gaps. They are coarse snapshots. A reported 0 W does not establish zero consumption between readings. The original Mac log, voltage and current, test coverage, comparison eligibility and raw CSV download stay unchanged.

**Combined energy** uses the larger of the integrated Mac samples and the plug’s hourly Wh for complete clock hours with significant gaps. It adds only the difference. Partial hours keep the Mac estimate, so some usage can remain missing. Hourly totals can be rounded. A five-minute sample is never multiplied by five minutes to estimate missing energy. Test comparisons and CSV exports use the original log. Plug history stays on the Mac in plug_history.sqlite3.

## Optional file import

In Terminal, change to the project directory. For a CSV or XLSX file use one column of interval start dates and times, and one column of values. Choose W for five-minute snapshots, or Wh or kWh for hourly energy. Times without offsets are interpreted in the Mac's local time zone. The import expects start times, not end times. Check the file first. Skip any introductory rows and headers.

    cd ~/Projects/tapo-voltage-monitor
    .venv/bin/python import_history.py --help

For example, for a file with one heading row, timestamps in column 1 and five-minute watts in column 2, replace the path and sheet name with your own.

    .venv/bin/python import_history.py "/path/to/file.xlsx" --sheet "Day" --plug P110 --unit W --time-col 1 --value-col 2 --skip 1

For CSV omit --sheet. Use --format for non-ISO timestamp text. Check dates and units in the preview, then repeat with --apply. Direct plug values take precedence. Import only the same plug’s data. Unsupported layouts such as separate date and time columns require conversion first.
