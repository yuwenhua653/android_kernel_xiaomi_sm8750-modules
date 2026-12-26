# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from annibale_of_tables import OF_ID, SYMBOL, compatible_rows, internal_matches, table_symbols


def row(c=b'qcom,dmof'):
    return OF_ID.pack(b'', b'', c, b'\1')


def fixture(info=1, section=1, index=1, size=400, data=None):
    data = row() + bytes(200) if data is None else data
    return {'.rodata': b'padding\0' + data,
            '.symtab': bytes(24) + SYMBOL.pack(index, info, 0, section, 8, size),
            '.strtab': b'\0qcom_dmof_match\0'}


class TestInternalTables(unittest.TestCase):
    def test_valid_compatible_only_rows(self):
        self.assertEqual(OF_ID.size, 200)
        self.assertEqual(SYMBOL.size, 24)
        self.assertEqual(compatible_rows(row() + row(b'qcom,i2c-pmic') + bytes(200)),
                         {'qcom,dmof', 'qcom,i2c-pmic'})
        self.assertEqual(table_symbols(fixture()), {'qcom,dmof': ['qcom_dmof_match']})

    def test_reject_partial_strings_or_unterminated_table(self):
        for data in (row() + row(), row() + bytes(199), row() + bytes(400),
                     row(b'ab\0cd') + bytes(200), row(b'x' * 128) + bytes(200),
                     row(b'qcom,*') + bytes(200), row(b'\xff') + bytes(200),
                     b'a' + row()[1:] + bytes(200), row() + bytes(199) + b'\1'):
            self.assertFalse(compatible_rows(data))

    def test_skip_unrelated_symbols_and_sections(self):
        for parts in (fixture(info=2), fixture(size=399), fixture(section=0), fixture(section=0xfff1)):
            self.assertEqual(table_symbols(parts), {})
        self.assertEqual(table_symbols({k.replace('.rodata', '.debug_info'): v
                                        for k, v in fixture().items()}), {})

    def test_malformed_symbols(self):
        for parts in (fixture(index=500), fixture(size=600), {}, {**fixture(), '.symtab': bytes(23)}):
            with self.assertRaises(ValueError):
                table_symbols(parts)

    def test_no_double_count_for_exported_compatible(self):
        with patch('annibale_of_tables.sections', return_value=fixture()):
            self.assertFalse(internal_matches(Path('a.ko'), {'qcom,dmof'}))
            self.assertIn('qcom,dmof', internal_matches(Path('a.ko'), {'qcom,other'}))
