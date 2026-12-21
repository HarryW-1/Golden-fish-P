import io
import tempfile
import unittest
from unittest.mock import Mock
from pathlib import Path

from ui_probe import Probe, analyze, device_id, install_tools

APP = "com.example.cars"
WINDOW = "432 u0 com.example.cars/.Cars"


def xml(nodes):
    return (f'<hierarchy><node package="{APP}" bounds="[0,0][945,2048]">'
            + nodes + '</node></hierarchy>UI hierchary dumped to: /dev/stdout').encode()


def field(s, x, y, attr="text"):
    return f'<node package="{APP}" {attr}="{s}" bounds="[{x},{y}][{x+90},{y+30}]"/>'


CARD = (field("宝马 5系 2025款 530Li 48V 2.0T 领先型 M运动套装",390,778,"content-desc")
        + field("2026年 / 0.6万公里",390,870) + field("30.9万",780,875) + field("金华",840,930))


class ProbeTests(unittest.TestCase):
    def test_read_one(self):
        raw = xml(CARD + field("测试账号",10,12) + field("13900001111",115,56))
        cars, msg = analyze(raw,APP)
        self.assertIn("本屏解析 1 条", msg)
        self.assertEqual((cars[0].year,cars[0].km,cars[0].price),(2026,6000,30.9))
        self.assertTrue(all(t not in msg for t in ("530Li","金华","测试账号","13900001111",APP)))

    def test_detail(self):
        fields = [("车源详情",300,110), ("在店宝马5系2025款530Li",55,665), ("￥30.9万",55,803),
                  ("上牌时间",90,1280),("表显里程",315,1280),("2026-01-22",72,1330),
                  ("0.6万公里",286,1330),("车身|内饰",302,1410),("黑色|红色",311,1460)]
        cars, summary = analyze(xml("".join(field(*f) for f in fields)).replace(b'945',b'705'), APP)
        self.assertIn("详情",summary)
        self.assertEqual((cars[0].registered,cars[0].body,cars[0].interior),("2026-01-22","黑色","红色"))

    def test_other_app(self):
        cars, msg = analyze(xml(CARD),"com.example.other")
        self.assertEqual(cars,[])
        self.assertIn("文字节点 0",msg)

    def test_private_elements(self):
        raw=xml(field("2025款",220,40).replace("<node ",'<node password="true" ')
                +field("车辆位置",310,60).replace("<node ",'<node class="android.widget.EditText" '))
        self.assertIn("文字节点 0",analyze(raw,APP)[1])

    def test_authorization(self):
        for status, regex in [(b"","未检测"),(b"A\tunauthorized","未授权"),(b"A\toffline","未就绪"),
                              (b"A\tdevice\nB\tdevice","多个设备")]:
            with self.assertRaisesRegex(RuntimeError,regex):
                device_id(b"List of devices attached\r\n"+status)
        self.assertEqual(device_id(b"List of devices attached\r\nA\tdevice\r\n"),"A")

    def test_changed_focus(self):
        p=Probe.__new__(Probe)
        p.focus=Mock(side_effect=[WINDOW,"other"])
        p.run=Mock(return_value=xml(CARD))
        with self.assertRaisesRegex(RuntimeError,"窗口改变"):
            p.read(WINDOW)

    def test_cleanup(self):
        p=Probe.__new__(Probe)
        p.focus=Mock(return_value=WINDOW)
        p.run=Mock(side_effect=[b"no stdout",b"saved",xml(CARD),b""])
        cars,_=p.read(WINDOW)
        self.assertEqual(len(cars),1)
        path=p.run.call_args_list[1].args[-1]
        self.assertTrue(path.startswith("/data/local/tmp/fish-"))
        p.run.assert_called_with("shell","rm","-f",path)

    def test_aggregate_not_empty(self):
        _, msg=analyze(xml(field("宝马5系2025款2026年/0.6万公里30.9万",38,775)),APP)
        self.assertIn("年款 1",msg)
        self.assertIn("金额 1",msg)
        self.assertIn("里程 1",msg)

    def test_reject_bad_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/"platform-tools"
            with self.assertRaisesRegex(RuntimeError,"校验失败"):
                install_tools(io.BytesIO(b"invalid"),target)
            self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
