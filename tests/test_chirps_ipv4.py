"""Offline regression tests for the CHIRPS IPv4 connection fallback."""

from __future__ import annotations

import socket
import unittest
from unittest import mock

from src.audit.sources import chirps


URL = "https://coastwatch.pfeg.noaa.gov/erddap/test.csv"


class IPv4FallbackTests(unittest.TestCase):
    def test_initial_network_failure_then_ipv4_success_records_metadata(self):
        attempts = []
        resolver = mock.Mock()
        with mock.patch.object(chirps, "_fetch_url", side_effect=[
            OSError("network is unreachable"), b"ok",
        ]) as fetch, mock.patch.object(chirps.time, "sleep") as sleep:
            result = chirps._http_get_real(
                URL, 2, attempts_sink=attempts, getaddrinfo=resolver,
            )

        self.assertEqual(result, b"ok")
        self.assertEqual([call.kwargs["family"] for call in fetch.call_args_list], [
            socket.AF_UNSPEC, socket.AF_INET,
        ])
        self.assertEqual(len(attempts), 1)
        self.assertTrue(attempts[0]["ipv4_fallback"])
        self.assertEqual(attempts[0]["host"], "coastwatch.pfeg.noaa.gov")
        sleep.assert_called_once_with(chirps._RETRY_BASE_S)

    def test_initial_and_ipv4_failures_do_not_record_success_metadata(self):
        attempts = []
        with mock.patch.object(chirps, "_fetch_url", side_effect=OSError("network is unreachable")) as fetch, \
             mock.patch.object(chirps.time, "sleep"):
            with self.assertRaises(chirps.ChirpsError):
                chirps._http_get_real(URL, 2, attempts_sink=attempts)

        self.assertEqual(fetch.call_count, chirps._MAX_RETRIES)
        self.assertEqual(attempts, [])
        self.assertEqual(
            [call.kwargs["family"] for call in fetch.call_args_list],
            [socket.AF_UNSPEC, socket.AF_INET, socket.AF_INET],
        )

    def test_http_4xx_is_never_retried(self):
        attempts = []
        error = chirps._FetchHTTPError(404, b"not found", {})
        with mock.patch.object(chirps, "_fetch_url", side_effect=error) as fetch, \
             mock.patch.object(chirps.time, "sleep") as sleep:
            with self.assertRaisesRegex(chirps.ChirpsError, "will not retry"):
                chirps._http_get_real(URL, 2, attempts_sink=attempts)

        fetch.assert_called_once()
        sleep.assert_not_called()
        self.assertEqual(attempts, [])

    def test_retry_limit_and_exponential_backoff(self):
        with mock.patch.object(chirps, "_fetch_url", side_effect=OSError("timed out")) as fetch, \
             mock.patch.object(chirps.time, "sleep") as sleep:
            with self.assertRaises(chirps.ChirpsError):
                chirps._http_get_real(URL, 2)

        self.assertEqual(fetch.call_count, 3)
        self.assertEqual(
            [call.args[0] for call in sleep.call_args_list],
            [chirps._RETRY_BASE_S, chirps._RETRY_BASE_S * 2],
        )

    def test_fetch_uses_injected_resolver_and_verified_tls_context(self):
        resolver = mock.Mock()
        response = mock.Mock(status=200, headers={})
        response.read.return_value = b"body"
        connection = mock.Mock()
        connection.getresponse.return_value = response

        with mock.patch.object(chirps.ssl, "create_default_context", wraps=chirps.ssl.create_default_context) as context_factory, \
             mock.patch.object(chirps, "_FamilyHTTPSConnection", return_value=connection) as connection_factory:
            body = chirps._fetch_url(
                URL, 3, family=socket.AF_INET, getaddrinfo=resolver,
            )

        self.assertEqual(body, b"body")
        context_factory.assert_called_once_with()
        tls_context = connection_factory.call_args.kwargs["context"]
        self.assertTrue(tls_context.check_hostname)
        self.assertEqual(tls_context.verify_mode, chirps.ssl.CERT_REQUIRED)
        self.assertIs(connection_factory.call_args.kwargs["getaddrinfo"], resolver)
        connection.connect.assert_called_once()
        connection.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
