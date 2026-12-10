import json
import socket
import subprocess
import time
import unittest
from unittest.mock import patch, MagicMock
from relay import poll_delay, read_reply, SOCKET_TIMEOUT_SECONDS, HTTP_TIMEOUT_SECONDS
from worker import remaining_ms, bounded_public_job, PUBLIC_JOB_SECONDS

class RelayBudgetTests(unittest.TestCase):
    def test_polling_backoff(self):
        self.assertEqual(poll_delay(None), 60)
        self.assertEqual(poll_delay({"id": "job"}), 5)
        self.assertEqual([poll_delay(None, n) for n in range(1, 6)], [60, 120, 240, 300, 300])
        self.assertEqual(86400 // poll_delay(None), 1440)

    def test_budget_order(self):
        self.assertLess(PUBLIC_JOB_SECONDS + 5, SOCKET_TIMEOUT_SECONDS)
        self.assertLess(SOCKET_TIMEOUT_SECONDS + 2 * HTTP_TIMEOUT_SECONDS, 150)
        self.assertEqual(remaining_ms(time.monotonic()+10, 1000), 1000)
        with self.assertRaises(TimeoutError):
            remaining_ms(time.monotonic()-1, 1000)

    def test_reply_and_expired_deadline(self):
        a,b=socket.socketpair()
        with a,b:
            with self.assertRaises(TimeoutError):
                read_reply(a, time.monotonic()-1)
        a,b=socket.socketpair()
        with a,b:
            b.sendall(b'{"ok":false,"error":"relay_failed"}\n')
            self.assertEqual(read_reply(a,time.monotonic()+1),{"ok":False,"error":"relay_failed"})

    def test_public_child_timeout_kills_group(self):
        proc=MagicMock(pid=12345)
        proc.communicate.side_effect=[subprocess.TimeoutExpired("worker",65),(b"",b"")]
        with patch("worker.subprocess.Popen",return_value=proc),patch("worker.os.killpg") as kill:
            self.assertEqual(bounded_public_job({}),{"ok":False,"error":"browser_operation_failed"})
            kill.assert_called_once()
            self.assertEqual(kill.call_args.args[0],12345)
            self.assertEqual(proc.communicate.call_args.kwargs["timeout"],5)

    def test_public_child_rejects_nonpublic_request(self):
        result=bounded_public_job({"action":"health"})
        self.assertEqual(result,{"ok":False,"error":"browser_operation_failed"})

if __name__=="__main__":
    unittest.main()
