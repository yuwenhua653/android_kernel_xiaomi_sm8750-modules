# SPDX-License-Identifier: GPL-2.0-only
"""No device required. Exercise the exact read paths used by the variants."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[2] / 'xiaomi/variants/annibale'


class AnnibaleVariantsTest(unittest.TestCase):
    def compile_and_run(self, source):
        with tempfile.TemporaryDirectory() as folder:
            binary = Path(folder) / "check"
            compiler = shlex.split(os.environ.get('HOSTCC', 'cc'))
            subprocess.run(compiler + ['-std=c11', '-Wall', '-Wextra', '-Werror',
                                       '-I', str(SOURCE), '-x', 'c', '-', '-o', str(binary)],
                           input=source, text=True, check=True)
            subprocess.run([binary], check=True)

    def test_master_id_and_mode(self):
        self.compile_and_run(r"""
#include <assert.h>
#include <errno.h>
#include <string.h>
#include "pump_read.h"

struct bus { unsigned int step; int value[4]; };
static int read_reg(void *data, unsigned char reg)
{
    struct bus *bus = data;
    static const unsigned char sequence[] = {0x6e, 0x0b, 0x0e, 0x6e};
    assert(bus->step < sizeof(sequence));
    assert(reg == sequence[bus->step]);
    return bus->value[bus->step++];
}

int main(void)
{
    struct pump_snapshot out;
    int id, mode, i;
    for (id = 0; id < 256; ++id) {
        if (id == 0x46 || id == 0x85)
            continue;
        struct bus b = {0, {id, 0, 0, id}};
        assert(pump_snapshot_read(&b, read_reg, &out) == -ENODEV && b.step == 1);
    }
    for (i = 0; i < 4; ++i) {
        struct bus b = {0, {0x85, 0, 0, 0x85}};
        b.value[i] = -EREMOTEIO;
        assert(pump_snapshot_read(&b, read_reg, &out) == -EREMOTEIO);
        assert(b.step == (unsigned int)i + 1);
    }
    for (mode = 0; mode < 256; ++mode) {
        struct bus sc = {0, {0x85, 0x80, mode, 0x85}};
        struct bus sy = {0, {0x46, 0, mode, 0x46}};
        if (mode & 8) {
            assert(pump_snapshot_read(&sc, read_reg, &out) == -EAGAIN);
            assert(pump_snapshot_read(&sy, read_reg, &out) == -EAGAIN);
            continue;
        }
        assert(!pump_snapshot_read(&sc, read_reg, &out));
        assert(!strcmp(out.chip, "SC8585") && out.charge_enabled == 1);
        assert(out.mode == (unsigned int)(mode & 7) && out.sync_enabled == !!(mode & 0x80));
        assert(!pump_snapshot_read(&sy, read_reg, &out));
        assert(!strcmp(out.chip, "SY6541") && out.charge_enabled == 0);
        assert(out.mode == (unsigned int)(mode & 7) && out.sync_enabled == -1);
    }
    struct bus changed = {0, {0x85, 0, 0, 0x46}};
    assert(pump_snapshot_read(&changed, read_reg, &out) == -EAGAIN);
    return 0;
}
""")

    def test_ffu_descriptor_and_privacy(self):
        self.compile_and_run(r"""
#include <assert.h>
#include <errno.h>
enum {
    QUERY_DESC_IDN_DEVICE = 0,
    DEVICE_DESC_PARAM_SPEC_VER = 0x10,
    DEVICE_DESC_PARAM_SN = 0x16,
    DEVICE_DESC_PARAM_MANF_ID = 0x18,
    DEVICE_DESC_PARAM_UFS_FEAT = 0x1f,
    DEVICE_DESC_PARAM_FFU_TMT = 0x20,
    DEVICE_DESC_PARAM_PRDCT_REV = 0x2a,
};
static unsigned int get_unaligned_be16(const unsigned char *in)
{
    return (in[0] << 8) | in[1];
}
#include "ffu_read.h"

int main(void)
{
    unsigned char d[0x2b] = {[0] = sizeof(d), [0x10] = 4, [0x11] = 0x10,
                            [0x18] = 0xab, [0x19] = 0xcd, [0x1f] = 0x17,
                            [0x20] = 4, [0x2a] = 5};
    struct ffu_device out;
    unsigned int i;
    for (i = 0; i < sizeof(d); ++i)
        assert(ffu_parse_device(d, i, &out) == -EPROTO);
    assert(!ffu_parse_device(d, sizeof(d), &out));
    assert(out.spec == 0x0410 && out.manufacturer == 0xabcd);
    assert(out.features == 0x17 && out.timeout == 4 && out.revision_index == 5);
    for (i = 0; i <= 255; ++i) {
        d[0] = i;
        if (i != sizeof(d))
            assert(ffu_parse_device(d, sizeof(d), &out) == -EPROTO);
    }
    d[0] = sizeof(d);
    d[1] = 3;
    assert(ffu_parse_device(d, sizeof(d), &out) == -EPROTO);
    d[1] = 0;
    d[0x16] = d[0x2a];
    assert(ffu_parse_device(d, sizeof(d), &out) == -EPROTO);
    d[0x2a] = 0;
    assert(ffu_parse_device(d, sizeof(d), &out) == -ENODATA);
    return 0;
}
""")

    def test_query_paths_are_read_only(self):
        cp = (SOURCE / 'sc8581_sy6541.c').read_text()
        ffu = (SOURCE / 'ufs_ffu.c').read_text()
        self.assertIn('i2c_smbus_read_byte_data', cp)
        self.assertIn('of_find_i2c_device_by_node', cp)
        self.assertIn('UPIU_QUERY_OPCODE_READ_ATTR', ffu)
        self.assertIn('QUERY_ATTR_IDN_FFU_STATUS', ffu)
        for text in (cp, ffu):
            for token in ('i2c_smbus_write', 'i2c_transfer(', 'i2c_master_send',
                          'i2c_new_', 'module_i2c_driver', 'module_platform_driver',
                          'MODULE_DEVICE_TABLE', 'request_firmware', 'scsi_execute',
                          'UPIU_QUERY_OPCODE_WRITE', 'kernel_restart', 'kernel_write',
                          'filp_open', 'reboot_notifier'):
                self.assertNotIn(token, text)
            self.assertIn('module_param(enable_query, bool, 0400);', text)
            self.assertIn('return enable_query ? 0 : -ENODEV;', text)
            self.assertNotIn('.set =', text)

    def test_board_variants_require_explicit_opt_in(self):
        for entry, flag, compatible in (
                ('nfc/st21nfc.c', 'enable_st21', 'st,st21nfc'),
                ('nfc/st54spi_gpio.c', 'enable_st54', 'st,st54spi_gpio'),
                ('rsmc/rsmc_chiptype_select.c', 'enable_x801', 'xiaomi_rsmc')):
            text = (SOURCE / entry).read_text()
            self.assertIn(f'static bool {flag};', text)
            self.assertIn(f'if (!{flag})\n\t\treturn -ENODEV;', text)
            self.assertIn('of_device_is_available(', text)
            self.assertIn(f'"{compatible}"', text)
        nfc = (SOURCE / 'nfc/st21nfc.c').read_text()
        self.assertIn('nfc_hw_secure_check()', nfc)
        self.assertIn('DEVICE_ATTR_RO(i2c_addr)', nfc)
        self.assertNotIn('client->adapter->retries =', nfc)
        self.assertNotIn('DEVICE_ATTR_RW(i2c_addr)', nfc)
        netlink = (SOURCE / 'rsmc/x801/rsmc_msg_loop_x801.c').read_text()
        self.assertIn('GENL_ADMIN_PERM', netlink)
        self.assertIn('genl_unregister_family', netlink)
        self.assertIn('info->snd_portid', netlink)


if __name__ == '__main__':
    unittest.main()
