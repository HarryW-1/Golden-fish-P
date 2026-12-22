"""Isolated key setup tests. No real credential, clipboard or network access."""
import ctypes as ct
from ctypes import wintypes as wt
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import gf_keys as keys

OPEN, DEEP = keys.PROVIDERS
EXAMPLE = "sk-proj-" + "TEST_ONLY_A-b9" * 15


class KeyTests(unittest.TestCase):
    def test_wrappers(self):
        for value in [EXAMPLE, "  "+EXAMPLE+"\r\n", "“"+EXAMPLE+"”",
                      "Bearer "+EXAMPLE, "Authorization: Bearer "+EXAMPLE,
                      "setx OPENAI_API_KEY "+'"'+EXAMPLE+'"',
                      "$env:OPENAI_API_KEY = '"+EXAMPLE+"'",
                      "\ufeffOPENAI_API_KEY="+EXAMPLE+"\u200b"]:
            self.assertEqual(keys.normalize_key(OPEN,value),EXAMPLE)
        self.assertEqual(keys.normalize_key(DEEP,EXAMPLE*3),EXAMPLE*3)

    def test_actionable_errors(self):
        for value,hint in [("\x16","粘贴"),("sk-123","字符"),("sk-***","打码"),
                           (EXAMPLE+"\n"+EXAMPLE,"多行"),("DEEPSEEK_API_KEY="+EXAMPLE,"变量名"),
                           (EXAMPLE+" __","空格"),(EXAMPLE+"。","非英文")]:
            with self.assertRaisesRegex(ValueError,hint) as ctx:
                keys.normalize_key(OPEN,value)
            self.assertNotIn(EXAMPLE,str(ctx.exception))

    def test_blank_and_invalid_do_not_replace_old_key(self):
        with patch.object(keys,"save") as save:
            keys.update({OPEN:"",DEEP:""})
            with self.assertRaises(ValueError):
                keys.update({OPEN:EXAMPLE,DEEP:"short"})
            save.assert_not_called()

    def test_environment(self):
        with patch.dict(os.environ,{OPEN:"Bearer "+EXAMPLE}):
            self.assertEqual(keys.secret(OPEN),EXAMPLE)
        with patch.dict(os.environ,{OPEN:"short"}):
            with self.assertRaisesRegex(ValueError,"环境变量"):
                keys.secret(OPEN)

    @unittest.skipUnless(os.name=="nt","Windows native controls")
    def test_native_dialog(self):
        # Construct only a hidden test instance, using an isolated save callback.
        import gf_key_dialog as gui
        fn=gui.function
        checks=[]
        saved=[]
        def update(fields):
            if not saved:
                saved.append(fields.copy())
                raise ValueError("粘贴不完整，请重试")
            saved.append(fields.copy())
            return "OK"
        def bind(lib,name,restype,*types):
            if name=="MessageBoxW":
                return lambda *args: checks.append(args[1])
            if name=="EndDialog":
                return lambda hwnd,code: checks.append(code) or 1
            if name!="DialogBoxIndirectParamW":
                return fn(lib,name,restype,*types)
            create=fn(lib,"CreateDialogIndirectParamW",wt.HWND,*types)
            destroy=fn(lib,"DestroyWindow",wt.BOOL,wt.HWND)
            def test_dialog(*args):
                hwnd=create(*args)
                if not hwnd:
                    raise ct.WinError(ct.get_last_error())
                try:
                    send=fn(lib,"SendDlgItemMessageW",ct.c_ssize_t,wt.HWND,ct.c_int,wt.UINT,wt.WPARAM,wt.LPARAM)
                    field=ct.create_unicode_buffer(180)
                    for i in (101,102):
                        self.assertTrue(send(hwnd,i,0xd2,0,0))  # EM_GETPASSWORDCHAR
                    lib.SetDlgItemTextW(hwnd,101,"short")
                    args[3](hwnd,0x111,1,0)
                    lib.GetDlgItemTextW(hwnd,120,field,len(field))
                    self.assertIn("重试",field.value)
                    lib.SetDlgItemTextW(hwnd,101,EXAMPLE)
                    lib.GetDlgItemTextW(hwnd,111,field,len(field))
                    self.assertIn(str(len(EXAMPLE)),field.value)
                    args[3](hwnd,0x111,1,0)
                    return 1
                finally:
                    destroy(hwnd)
            return test_dialog
        with patch.object(gui,"function",bind):
            gui.prompt(keys.PROVIDERS,update)
        self.assertEqual(checks,["OK",1])
        self.assertEqual(saved[-1],{OPEN:EXAMPLE,DEEP:""})

    @unittest.skipUnless(os.name=="nt","Windows DPAPI")
    def test_encrypted_round_trip(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(keys,"environment_key",return_value=""), \
             patch.object(keys,"location",side_effect=lambda n:Path(temp)/n):
            reply=keys.update({OPEN:'Bearer '+EXAMPLE,DEEP:''})
            self.assertNotIn(EXAMPLE,reply)
            self.assertNotIn(EXAMPLE.encode(),(Path(temp)/OPEN).read_bytes())
            self.assertEqual(keys.secret(OPEN),EXAMPLE)
            self.assertFalse((Path(temp)/DEEP).exists())
