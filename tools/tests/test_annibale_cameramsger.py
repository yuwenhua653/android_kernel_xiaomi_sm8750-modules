#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Verify the actual cam_msger wire parser using its kernel ABI constants."""

import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
import unittest

DRIVER = (Path(__file__).resolve().parents[2] /
          'qcom/opensource/camera-kernel/drivers/cam_msger')


class CameraMessageTests(unittest.TestCase):
    def test_message_format(self):
        header = (DRIVER / 'cam_msger.h').read_text()
        constants = ['MSG_LEN_MAX', 'READER_ID_MAX', 'WRITE_ERROR_FORMAT_INVALID']
        declarations = [re.search(rf'^#define {c}\s+[-\d]+$', header, re.M)[0]
                        for c in constants]
        declarations.append(re.search(r'struct m_item \{[^}]+\};', header)[0])
        source = b'''
#include <assert.h>
#include <string.h>
#include <stdio.h>
''' + '\n'.join(declarations).encode() + b'''
#include "cam_msg_format.h"
int main(void)
{
    struct m_item item;
    char wire[MSG_LEN_MAX + 1];
    const char *message = "snd|mind|provider|3|preview";
    assert(!cam_msg_parse(message, strlen(message), &item));
    assert(!strcmp(item.to, "mind") && !strcmp(item.from, "provider"));
    assert(!strcmp(item.data, "provider|3|preview"));
    assert(cam_msg_parse("snd||provider|x", 15, &item) == WRITE_ERROR_FORMAT_INVALID);
    assert(cam_msg_parse("snd|to||x", 9, &item) == WRITE_ERROR_FORMAT_INVALID);
    assert(cam_msg_parse("snd|to|from", 11, &item) == WRITE_ERROR_FORMAT_INVALID);
    memset(wire, 'a', sizeof(wire));
    memcpy(wire, "snd|", 4);
    wire[4 + READER_ID_MAX] = '|';
    memcpy(wire + 5 + READER_ID_MAX, "b|c", 3);
    assert(cam_msg_parse(wire, 8 + READER_ID_MAX, &item) == WRITE_ERROR_FORMAT_INVALID);
    memset(wire, 'b', sizeof(wire));
    memcpy(wire, "snd|to|", 7);
    wire[7 + READER_ID_MAX] = '|';
    assert(cam_msg_parse(wire, 9 + READER_ID_MAX, &item) == WRITE_ERROR_FORMAT_INVALID);
    memcpy(wire, "snd|to|from|", 12);
    assert(!cam_msg_parse(wire, MSG_LEN_MAX - 1, &item));
    assert(strlen(item.data) == MSG_LEN_MAX - 1 - 7);
    assert(cam_msg_parse(wire, MSG_LEN_MAX, &item) == WRITE_ERROR_FORMAT_INVALID);
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'test'
            subprocess.run(shlex.split(os.environ.get('CC', 'cc')) +
                           ['-x', 'c', '-std=c11', '-Wall', '-Wextra', '-Werror',
                            '-I', str(DRIVER), '-', '-o', str(exe)],
                           input=source, check=True)
            subprocess.run([exe], check=True)


if __name__ == '__main__':
    unittest.main()
