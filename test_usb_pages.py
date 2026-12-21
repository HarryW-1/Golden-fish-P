import unittest
from unittest.mock import Mock, patch

from test_ui_probe import APP, WINDOW, CARD, field, xml
from ui_probe import Probe, make_view
from usb_pages import collect


def screen(fields):
    return make_view(xml("".join(field(*f) for f in fields)), APP)


def top():
    # Same counts as a detail landing screen: 21 nodes, one price/model, no km.
    return screen([("车源详情",300,110), ("车源编号：12345678",40,530),
                   ("在店宝马5系2025款530Li",55,665), ("领先型M运动套装自动挡",55,723),
                   ("￥30.9万",55,803)] + [(f"按钮{i}",600,1200+40*i) for i in range(16)])


def lower(*more):
    return screen([("车源详情",300,110), ("车辆信息",55,420),
                   ("发布时间",90,250), ("2026-02-28",70,310),
                   ("上牌时间",90,540), ("表显里程",420,540),
                   ("2026-01-22",90,618), ("0.6万公里",414,618),
                   ("新车指导价",690,1000), ("48.59万",710,1078), *more])


class PageTests(unittest.TestCase):
    def test_first_screen_then_table(self):
        phone, log = Mock(), Mock()
        phone.read_view.side_effect = [top(),lower(("车身|内饰",420,740), ("黑色|红色",414,810))]
        car, = collect(phone,WINDOW,"",log)
        self.assertIn("文字节点 21　年款 1　金额 1　里程 0　年份 0", log.call_args_list[0].args[0])
        self.assertEqual((car.registered, car.price, car.km, car.body, car.interior),
                         ("2026-01-22",30.9,6000,"黑色","红色"))
        self.assertIn("领先型",car.title)
        self.assertNotIn("宝马",str(log.call_args_list))
        phone.swipe.assert_called_once()

    def test_third_screen_colors(self):
        phone = Mock()
        phone.read_view.side_effect = [top(), lower(), screen([("车源详情",240,115),
            ("车身|内饰",310,430),("白色|棕色",304,501)])]
        car, = collect(phone,WINDOW,"",Mock())
        self.assertEqual((car.km,car.body,car.interior),(6000,"白色","棕色"))

    def test_other_car(self):
        phone = Mock()
        phone.read_view.side_effect = [top(),lower(("车源编号：87654321",40,130))]
        with self.assertRaisesRegex(RuntimeError,"取消本次合并"):
            collect(phone,WINDOW,"",Mock())

    def test_stopped_scrolling(self):
        phone = Mock()
        phone.read_view.return_value = top()
        self.assertEqual(collect(phone,WINDOW,"",Mock()),[])
        phone.swipe.assert_called_once()

    def test_only_one_screen(self):
        phone = Mock()
        phone.read_view.return_value = top()
        collect(phone,WINDOW,"1",Mock())
        collect(phone,WINDOW,"l",Mock())
        phone.swipe.assert_not_called()

    def test_three_list_screens(self):
        phone = Mock()
        header = field("品牌价格筛选",50,190)
        phone.read_view.side_effect = [make_view(xml(header+CARD.replace("30.9",price)),APP)
                                      for price in ("30.9","31.5","29.0")]
        cars = collect(phone,WINDOW,"l",Mock())
        self.assertEqual([c.price for c in cars],[30.9,31.5,29])
        self.assertEqual(phone.swipe.call_count,2)

    def test_combined(self):
        page = screen([("宝马5系2025款530Li2026年/0.6万公里30.9万",40,500)])
        self.assertEqual(page.cars[0].km,6000)

    @patch("ui_probe.time.sleep")
    def test_swipe(self,sleep):
        phone=Probe.__new__(Probe)
        phone.focus=Mock(return_value=WINDOW)
        phone.run=Mock()
        phone.swipe(WINDOW,top())
        phone.run.assert_called_once_with("shell","input","swipe","472","1495","472","819","750")
        phone.focus.return_value="different"
        with self.assertRaisesRegex(RuntimeError,"窗口改变"):
            phone.swipe(WINDOW,top())
        self.assertEqual(phone.run.call_count,1)


if __name__ == "__main__":
    unittest.main()
