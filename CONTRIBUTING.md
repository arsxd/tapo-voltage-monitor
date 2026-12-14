# Contributing

Open an [issue](https://github.com/arsxd/tapo-voltage-monitor/issues/new) with the expected behavior, what happened and steps to reproduce it. For plug issues, include your OS, Python version, plug model and firmware version. Use synthetic readings or redact addresses, credentials, account numbers and household activity from logs and screenshots.

Run the tests from the project directory after installing `requirements.txt`.

```sh
python -m unittest discover -v
```

The test suite uses temporary data and simulated plug responses. For dashboard changes, also run the [demo](README.md#try-it-without-a-plug) and check the affected views in a browser.

| Files | Responsibility |
| --- | --- |
| `monitor.py`, `common.py` | Polling and configuration |
| `dashboard.py`, `index.html` | Local server, dashboard API and UI |
| `plug_history.py`, `import_history.py` | History storage and import |
| `mobile.py` | Optional home Wi-Fi relay |
| `demo_data.py`, `test_*.py` | Demo readings and automated tests |

Keep pull requests focused. Describe the behavior change and what you verified. Include screenshots for visible changes when they help reviewers.
