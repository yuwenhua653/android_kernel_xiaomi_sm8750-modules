#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Summarize an existing Annibale kernel/MCA text log from a single boot.

    python3 tools/annibale_pump_identity.py < saved-kernel-log.txt

Offline only. The caller must know which device and boot supplied the log.
No device access, raw text, addresses, serial numbers or paths in the result.
Exit 0 for consistent model evidence, 1 for missing or ambiguous evidence.
"""
import argparse
from collections import Counter
import json
import re
import sys


# Pin both the function and the source line to the reviewed builds. In the
# OS4.0.6.0.XPKCNXM driver, sc8581_probe routes ID 0x46 to sy6541_probe.
# Its other branch logs the ID as %x (including the original "sucess" typo)
# and handles 0x61, 0x81 and 0x85. Only 0x85 maps to vendor 3. A generic SC
# probe success or I2C binding therefore cannot identify an SC8585.
STOCK = 'OS4.0.6.0.XPKCNXM'
OSS = 'annibale-4628044'
R80 = 'annibale-r80'
SC, SY = 'SC8585', 'SY6541'
RULES = {
    ('cp_sc8581', 'cp_charge_detect_device', '2394'): (STOCK, 'sc_id', 'sucess read device id = '),
    ('cp_sc8581', 'sc8581_probe', '2499'): (STOCK, 'sy_dispatch', 'start sy6541 probe'),
    ('cp_sy6541', 'sy6541_probe', '1914'): (STOCK, 'sy_probe', 'probe success 0'),
    ('cp_sc8581', 'ops_cp_get_chip_vendor', '1820'): (STOCK, 'sc_vendor', ''),
    ('cp_sy6541', 'ops_cp_get_chip_vendor', '1336'): (STOCK, 'sy_vendor', ''),
    ('cp_sc8581', 'sc8581_probe', '2546'): (STOCK, 'sc_family', 'probe success 0'),
    # The OSS driver identifies SY6541 and stops before initialising the IC.
    ('cp_sc8581', 'cp_charge_detect_device', '1794'):
        (OSS, 'sy_declined', 'detected SY6541, requires its own driver'),
    ('cp_sc8581', 'ops_cp_get_chip_vendor', '1860'): (OSS, 'sc_vendor', ''),
    ('cp_sc8581', 'sc8581_probe', '2631'): (OSS, 'sc_family', 'probe success 0'),
    ('cp_sc8581', 'cp_charge_detect_device', '1798'): (OSS, 'unknown_id', 'unknown charge pump ID 0x'),
    # R80 also exposes the cached master_model, even after a declined probe.
    ('cp_sc8581', 'cp_charge_detect_device', '1795'):
        (R80, 'sy_declined', 'detected SY6541, requires its own driver'),
    ('cp_sc8581', 'ops_cp_get_chip_vendor', '1861'): (R80, 'sc_vendor', ''),
    ('cp_sc8581', 'sc8581_probe', '2734'): (R80, 'sc_family', 'probe success 0'),
    ('cp_sc8581', 'cp_charge_detect_device', '1799'): (R80, 'unknown_id', 'unknown charge pump ID 0x'),
}

# Only complete master records. Ignore unrelated logcat text, aliases, I2C
# addresses, register dumps and the slave's [1] records. Bare MCA lines,
# kernel timestamps, task/CPU markers and the MCA clock are accepted.
RECORD = re.compile(
    r'(?:<[0-7]>)?(?:\[ *[0-9]+\.[0-9]+\] *)?(?:\[ *[TC] *[0-9]+\] *)?'
    r'(?:\[[0-9]{2}:[0-9]{2}:[0-9]{2}:[0-9]{3}-[IE]\] *)?'
    r'\[(cp_sc8581|cp_sy6541)\]([a-z0-9_]+):([0-9]+) \[0\] (.+)'
)


def classify(lines):
    counts, sources, models = Counter(), set(), set()
    for line in lines:
        match = RECORD.fullmatch(line.strip())
        if not match:
            continue
        rule = RULES.get(match.group(1, 2, 3))
        if not rule:
            continue
        source, kind, prefix = rule
        body = match.group(4)
        if not body.startswith(prefix):
            continue
        value = body[len(prefix):]
        if kind in ('sc_id', 'unknown_id'):
            if not re.fullmatch('[0-9a-f]{1,2}', value):
                continue
            if kind != 'sc_id' or value != '85':
                kind = 'unknown_id'
        elif kind in ('sc_vendor', 'sy_vendor'):
            if not re.fullmatch('[0-9]+', value):
                continue
            if value != ('3' if kind == 'sc_vendor' else '5'):
                kind = 'unknown_id'
        elif value:
            continue
        sources.add(source)
        counts[kind] += 1
        if kind in ('sc_id', 'sc_vendor'):
            models.add(SC)
        elif kind.startswith('sy_'):
            models.add(SY)

    conflict = (len(sources) > 1 or len(models) > 1 or
                (SY in models and counts['sc_family']) or (models and counts['unknown_id']))
    identified = len(models) == 1 and not conflict
    return {
        'status': 'conflicting' if conflict else 'identified_in_log' if identified else 'unknown',
        'pump_model': next(iter(models)) if identified else 'unknown',
        'log_profiles': sorted(sources),
        'master_evidence_counts': dict(counts),
        'device_identity_verified': False,
        'charging_qualified': False,
    }


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    result = classify(line.decode('utf-8', errors='replace') for line in sys.stdin.buffer)
    print(json.dumps(result, sort_keys=True))
    return 0 if result['status'] == 'identified_in_log' else 1


if __name__ == '__main__':
    raise SystemExit(main())
