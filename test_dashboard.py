"""Dashboard concurrency and telemetry checks, using temporary files only."""
import asyncio
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import dashboard as d
import monitor


class DashboardTests(unittest.TestCase):
    def test_status_and_known_off_period(self):
        query = AsyncMock(return_value={
            "get_device_info": {"device_on": False, "rssi": -61, "on_time": 0, "alias":"private"},
            "get_emeter_data": {"voltage_mv":240000, "power_mw":0, "current_ma":0}})
        device = SimpleNamespace(protocol=SimpleNamespace(query=query))
        v,w,t,a,status = asyncio.run(monitor.read_sample(device, "voltage"))
        self.assertEqual((v,w,t,a), (240,0,0,0))
        self.assertEqual(status, {"device_on":False,"rssi":-61})
        state = {}
        for now, counter, on in [(1000,500,True),(1100,0,False),(1200,1,True)]:
            self.assertIsNone(monitor.check_outage("P",counter,now,state,{"device_on":on}))
        self.assertIsNotNone(monitor.check_outage("P",12,1500,state,{"device_on":True}))

    def test_concurrent_clients_and_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (d.ThreadingHTTPServer(("127.0.0.1",0),d.Handler) as server,
                  patch.multiple(d, SESSION_FILE=root/"sessions.json", PORT=server.server_port,
                                 LOG_FILE=root/"log.csv", OUTAGES_FILE=root/"outages.csv",
                                 CFG={"state_path":root/"state","plugs":{"P":""},"interval_seconds":3},
                                 responses={},_cache={"identity":None,"rows":[],"position":0}),
                  patch.object(d.plug_history,"DB",root/"history.sqlite3")):
                threading.Thread(target=server.serve_forever,daemon=True).start()
                def start(_):
                    conn = HTTPConnection("127.0.0.1", d.PORT,timeout=3)
                    try:
                        conn.request("POST","/sessions",json.dumps(dict(action="add",plug="P",
                            name="test",start=1234567890,end=None)),{"Content-Type":"application/json",
                            "Origin":f"http://127.0.0.1:{d.PORT}"})
                        return conn.getresponse().status
                    finally:
                        conn.close()
                try:
                    first = d.payload_bytes("1h")
                    self.assertIs(first,d.payload_bytes("1h"))
                    with ThreadPoolExecutor(4) as pool:
                        self.assertEqual(sorted(pool.map(start,range(4))),[204,400,400,400])
                    self.assertEqual(len(json.loads(d.payload_bytes("1h"))["sessions"]),1)
                finally:
                    server.shutdown()


class InsightTests(unittest.TestCase):
    def test_old_test_outside_visible_range(self):
        rows = [(1234567890+i, "P", 240, 10, .1) for i in range(0,31,3)]
        test = dict(start=1234567890, end=1234567920, plug="P",name="Old",id="old")
        with (patch.object(d,"read_rows",return_value=rows),
              patch.object(d,"sessions",return_value=[test]),
              patch.object(d,"read_outages",return_value=[]),
              patch.object(d,"meter_data",return_value=({},{})),
              patch.object(d.plug_history,"read",return_value={}),
              patch.dict(d.CFG,plugs={"P":"unused"})):
            for key in ("5m","1h","7d","all"):
                saved = d.build_payload(key)["sessions"][0]
                self.assertEqual(saved["seconds"],30)
                self.assertAlmostEqual(saved["wh"],10/120)

    def test_low_draw_excludes_tags_and_gaps(self):
        samples = [(t,240,.2,.01) for t in range(0,7201,3)]
        self.assertAlmostEqual(d.low_draw_periods(samples,[])[0]["wh"],.4)
        self.assertFalse(d.low_draw_periods(samples,[dict(start=30,end=80)]))
        self.assertFalse(d.low_draw_periods(samples[:100]+samples[120:],[]))
        self.assertFalse(d.low_draw_periods(samples,[dict(start=200,end=None)]))

    def test_voltage_and_event_boundaries(self):
        values=[None,0,d.V_LO,d.V_HI,d.V_HI+1,d.V_HI,d.V_HI+2]
        summary=d.voltage_distribution(values)
        self.assertEqual((summary["count"],summary["high"],summary["low"]),(5,2,0))
        self.assertEqual(summary["excluded"],1)
        self.assertEqual(summary["percentiles"],[d.V_LO,d.V_HI,d.V_HI+2])
        samples=[(i*3,v,0,None) for i,v in enumerate(values)]
        self.assertEqual(len(d.find_events("P",samples,10)),2)
        self.assertIsNone(d.bucketize(samples)["v"][1])
        with patch.object(d,"RAW_LIMIT",1), patch.object(d,"TARGET_BUCKETS",1):
            self.assertEqual(d.bucketize(samples)["vlo"][0],d.V_LO)
