"""Unit tests for the statement parser (B9, B10, B11)."""
from pathlib import Path

import pytest

from app.services.pdf_parser import parse_statement_text, _extract_upi_ref

SAMPLE_PDF = Path(__file__).resolve().parent.parent / "gpay_statement_20260401_20260430.pdf"


class TestDirectionRequired:
    def test_statement_header_is_not_a_transaction(self):
        # The B10 bug: date + amount + bare "to" parsed as a ₹45,000 expense
        text = (
            "Statement period 01 Apr 2026 to 30 Apr 2026\n"
            "Total money sent ₹45,000.00\n"
        )
        result = parse_statement_text(text)
        assert result.transactions == []
        assert result.skipped_no_direction == 1

    def test_paid_to_is_sent(self):
        text = "04 May 2026 1:42 PM Paid to Swiggy ₹450.00 UPI transaction ID: 123456789012\n"
        result = parse_statement_text(text)
        assert len(result.transactions) == 1
        txn = result.transactions[0]
        assert txn.is_sent is True
        assert txn.upi_ref == "123456789012"
        assert txn.amount == 450

    def test_received_from_is_not_sent(self):
        # The B11 bug: unknown direction defaulted to sent
        text = "05 May 2026 Received from Rahul Sharma ₹500.00 UPI transaction ID: 987654321098\n"
        result = parse_statement_text(text)
        assert len(result.transactions) == 1
        assert result.transactions[0].is_sent is False

    def test_received_block_with_credited_bank_line(self):
        # Real GPay statements append "Paid to <bank>" metadata to received
        # entries — "Received from" must win over that
        text = (
            "07 Apr, 2026\n08:41 PM\nReceived from Gourav Rajput\n"
            "UPI Transaction ID: 646386341446\nPaid to HDFC Bank 2352 ₹500\n"
        )
        result = parse_statement_text(text)
        assert len(result.transactions) == 1
        txn = result.transactions[0]
        assert txn.is_sent is False
        assert txn.amount == 500
        assert txn.merchant_name == "Gourav Rajput"

    def test_dates_are_timezone_aware(self):
        text = "04 May 2026 1:42 PM Paid to Swiggy ₹450.00\n"
        result = parse_statement_text(text)
        assert result.transactions[0].transaction_date.tzinfo is not None


class TestUpiRefExtraction:
    def test_labeled_ref_preferred(self):
        # Account-number 12-digit strings must not win over the labeled ID
        text = "Paid by A/c 111122223333 UPI transaction ID: 123456789012"
        assert _extract_upi_ref(text) == "123456789012"

    def test_bare_12_digits_without_upi_context_ignored(self):
        # The B9 bug: any 12-digit number (order ID, account no.) was taken as UPI ref
        assert _extract_upi_ref("Order no 123456789012 Paid to Amazon") is None

    def test_bare_12_digits_with_upi_context_accepted(self):
        assert _extract_upi_ref("UPI 123456789012") == "123456789012"

    def test_in_file_dedup_counts(self):
        block = "04 May 2026 Paid to Swiggy ₹450.00 UPI transaction ID: 123456789012\n"
        result = parse_statement_text(block + block)
        assert len(result.transactions) == 1
        assert result.deduped_in_file == 1

    def test_distinct_refs_not_deduped(self):
        text = (
            "04 May 2026 Paid to Swiggy ₹450.00 UPI transaction ID: 123456789012\n"
            "05 May 2026 Paid to Zomato ₹300.00 UPI transaction ID: 210987654321\n"
        )
        result = parse_statement_text(text)
        assert len(result.transactions) == 2
        assert result.deduped_in_file == 0


class TestRealStatement:
    @pytest.mark.skipif(not SAMPLE_PDF.exists(), reason="sample statement PDF not present")
    def test_sample_pdf_parses(self):
        pytest.importorskip("pypdfium2")
        from app.services.pdf_parser import parse_pdf

        result = parse_pdf(SAMPLE_PDF.read_bytes())
        assert result.transactions, "expected at least one transaction from the sample statement"
        for txn in result.transactions:
            assert txn.amount > 0
            assert txn.transaction_date.tzinfo is not None
