# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the checker against a merged tree, preserving the original fixture."""
from types import SimpleNamespace

from annibale_dcvs import check_dcvs


def check_dcvs_cases(tree):
    """Run after check_dcvs(tree) on a known-good merge. Return number of rejections."""
    nodes = tree.nodes
    m = '/soc/qcom,memlat'
    d = '/soc/qcom,dcvs'
    b = '/soc/qcom,bwmon-llcc-gold@240B3300'
    cpus = nodes[m + '/ddr/gold']['qcom,cpulist']
    table = nodes[m + '/ddr/gold']['qcom,cpufreq-memfreq-tbl']
    pmu = nodes['/soc/qcom,pmu']['qcom,pmu-events-tbl']
    cases = [
        ('/soc/qcom,pmu', 'qcom,pmu-events-tbl', pmu[:7] + b'\x7f' + pmu[8:]),
        ('/soc/qcom,scmi/protocol@80', 'status', b'disabled\0'),
        (d + '/ddr/fp', 'status', b'disabled\0'),
        (d + '/llcc/sp', 'interconnects', nodes[d + '/ddr/sp']['interconnects']),
        (m + '/ddr', 'qcom,sampling-path', nodes[m + '/llcc']['qcom,sampling-path']),
        (m + '/ddr/gold', 'qcom,cpulist', cpus[:4] + cpus[:4] + cpus[8:]),
        (m + '/ddr/gold', 'qcom,cpufreq-memfreq-tbl', table[:-4]),
        (m + '/ddr/gold', 'qcom,cpufreq-memfreq-tbl', table[:8] + table[:8] + table[16:]),
        (b, 'reg-names', b'global_base\0base\0'),
        (b, 'interrupts', bytes.fromhex('00000000 00000246 00000004')),
        (b, 'qcom,count-unit', bytes(4)),
        ('/soc/qcom,llcc-ddr-vote', 'qcom,target-dev', nodes[b]['qcom,target-dev']),
        ('/soc/qcom,llcc-ddr-vote', 'qcom,secondary-map', bytes(8)),
    ]
    for path, key, bad in cases:
        modified = dict(nodes)
        modified[path] = {**nodes[path], key: bad}
        trial = SimpleNamespace(nodes=modified, children=tree.children)
        try:
            check_dcvs(trial)
        except ValueError:
            continue
        raise AssertionError(f'accepted invalid {path} {key}')
    return len(cases)
