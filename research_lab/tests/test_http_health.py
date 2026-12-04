"""Exercise the actual HTTP server and ASGI middleware using stdlib only."""
import os
import socket
import tempfile
import threading
import time
import unittest
from urllib.request import urlopen, Request
from urllib.error import HTTPError, URLError
from unittest.mock import patch

class HealthHTTPTests(unittest.TestCase):
    def test_health_and_auth_via_asgi(self):
        import json
        import uvicorn
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "LAB_LOCAL_DIR":folder,"LAB_INGEST_TOKEN":"unit-test-token",
        }):
            from research_lab.api import app
            with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as listener:
                listener.bind(("127.0.0.1",0))
                listener.listen(16)
                port=listener.getsockname()[1]
                server=uvicorn.Server(uvicorn.Config(app,log_level="error",lifespan="on"))
                thread=threading.Thread(target=server.run,kwargs={"sockets":[listener]},daemon=True)
                thread.start()
                try:
                    deadline=time.monotonic()+15
                    while not server.started and thread.is_alive() and time.monotonic()<deadline:
                        time.sleep(.05)
                    self.assertTrue(server.started,"Uvicorn failed to start")
                    root=f"http://127.0.0.1:{port}"
                    with urlopen(root+"/health",timeout=5) as response:
                        self.assertEqual(response.status,200)
                        self.assertTrue(json.load(response)["ok"])
                    for req in (Request(root+"/status"),Request(root+"/ingest",data=b"{}",headers={"Content-Type":"application/json"})):
                        with self.assertRaises(HTTPError) as err:
                            urlopen(req,timeout=5)
                        self.assertIn(err.exception.code,(401,503))
                        err.exception.close()
                finally:
                    server.should_exit=True
                    thread.join(timeout=10)
                self.assertFalse(thread.is_alive(),"Uvicorn did not stop")
