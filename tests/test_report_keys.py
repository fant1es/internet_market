import re
from pathlib import Path

from app.i18n import _STRINGS

TX_KEYS = ("topup", "payment", "refund")   # значения TX_KEYS из report_service.py


def test_report_keys_have_translations():
    text = Path("app/services/report_service.py").read_text(encoding="utf-8")
    keys = set(re.findall(r'\bt\("([a-z_]+)"', text)) | {f"tx.{k}" for k in TX_KEYS}
    assert keys, "в report_service.py не найдено ни одного t(...)"
    for lang in _STRINGS:
        missing = sorted(k for k in keys if f"report.{k}" not in _STRINGS[lang])
        assert not missing, f"Нет перевода отчётов ({lang}): {missing}"
