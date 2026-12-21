import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from golden_fish import Phone, scan
from gf import interpret, Screen
from dataclasses import replace
from listings import Batch, parse_rows, read_rows


def line(text, x=10, y=10):
    return ([[x, y], [x+50, y], [x+50, y+20], [x, y+20]], text, .99)


def example(price="9.68万"):
    return list(parse_rows(["大众 迈腾", "2020年丨6.7万公里丨杭州", price]))


class Tests(unittest.TestCase):
    def test_split_rows(self):
        boxes = [line("4.2万公里", 100, 60), line("本田雅阁"), line("12.8万", y=100),
                 line("2021年|", y=62), line("|上海", 210, 58)]
        car, = parse_rows(list(read_rows(boxes)))
        self.assertEqual((car.title, car.year, car.km, car.price, car.info),
                         ("本田雅阁", 2021, 42000, 12.8, "2021年|4.2万公里|上海"))

    def test_ambiguous_price(self):
        for price in ("首付2万", "指导价9万", "9万8万", "优惠1万", "月供0.3万", "5万公里", "9-12万"):
            self.assertFalse(example(price), price)

    def test_no_next_car_price(self):
        cars = list(parse_rows(["前一辆车", "3万公里", "后一辆车", "43000km", "8万元"]))
        self.assertEqual([(c.title, c.year, c.km) for c in cars], [("后一辆车", None, 43000)])

    def test_repeat_and_change(self):
        with tempfile.TemporaryDirectory() as directory:
            batch = Batch(directory)
            self.assertEqual(batch.add(example(), "</script><script>"), 1)
            self.assertEqual(batch.add(example(), "2"), 0)
            self.assertNotIn("</script><script>", batch.save().read_text(encoding="utf-8"))
            later = Batch(directory)
            later.add(example() + example("8.98万"), "3")
            self.assertEqual([row["fresh"] for row in later.items.values()], [False, True])

    def test_stop_on_window_switch(self):
        phone = Phone.__new__(Phone)
        phone.window = "123 u0 com.example/.List"
        phone.run = Mock(side_effect=[b"mCurrentFocus=Window{123 u0 com.example/.List}",
                                      b"image", b"mCurrentFocus=Window{321 u0 com.example/.Login}"])
        with self.assertRaisesRegex(RuntimeError, "窗口改变"):
            phone.screen()

    def test_stop_on_verification(self):
        with self.assertRaisesRegex(RuntimeError, "验证"):
            interpret([line("请完成验证")], 945, 2048)

    @patch("golden_fish.time.sleep")
    def test_swipe_limits(self, sleep):
        for pages, cars, swipes in [(1, example(), 0), (5, [], 0), (5, example(), 1)]:
            with tempfile.TemporaryDirectory() as directory:
                phone = Mock()
                reader = Mock()
                reader.read.return_value = Screen(cars, "generic")
                scan(phone, reader, Batch(Path(directory)), pages)
                phone.open_photo.assert_not_called()
                self.assertEqual(phone.swipe.call_count, swipes)


def card_screen(amount="30.9万"):
    return interpret([
        line("品牌",250,230), line("价格",455,230), line("筛选",800,230),
        line("宝马5系2026",40,320), line("2023年/5万公里",387,390),
        line("48.88万",750,390), line("检测",390,760),
        line("宝马5系2025款530Li",490,760), line("48V2.0T领先型M运动套装",390,810),
        line("2026年 / 0.6万公里",390,870), line(amount,780,875),
        line("2026-12-20 14:00:59",390,930), line("金华",840,930),
    ], 945, 2048)


def detail_screen(reg="2026-01-22"):
    return interpret([
        line("车源详情",300,110), line("车源编号：12345678",40,530),
        line("在店宝马5系2025款530Li48V2.0T领先",45,670), line("型M运动套装自动挡",45,721),
        line("￥30.9万",55,805), line("2026-03-30 17:54:31",50,900),
        line("上牌时间",102,1280), line("表显里程",315,1280),
        line(reg,77,1330), line("0.6万公里",292,1330),
        line("车身|内饰",308,1410), line("黑色丨红色",307,1460),
        line("新车指导价",505,1535), line("48.59万",520,1585),
        line("2027-01-27",280,1730), line("车辆位置",500,1680), line("浙江-金华-永康",460,1730),
    ], 705, 2048)


class GFTests(unittest.TestCase):
    def test_card(self):
        car, = card_screen().cars
        self.assertEqual(car.title, "宝马 5系 2025款 530Li 48V 2.0T 领先型 M运动套装")
        self.assertEqual((car.year, car.registered, car.km, car.price, car.city), (2026,"",6000,30.9,"金华"))

    def test_overlay(self):
        screen = card_screen("微信分享")
        self.assertIsNone(screen.cars[0].price)
        self.assertTrue(screen.cars[0].review)
        self.assertFalse(screen.targets)

    def test_detail(self):
        car, = detail_screen().cars
        self.assertEqual((car.registered,car.km,car.price,car.body,car.interior,car.code),
                         ("2026-01-22",6000,30.9,"黑色","红色","12345678"))
        self.assertIn("领先型",car.title)
        self.assertEqual(detail_screen("2026-02-30").cars[0].registered, "")

    def test_merge(self):
        with tempfile.TemporaryDirectory() as directory:
            batch = Batch(directory)
            batch.add(card_screen().cars,"a")
            batch.add(detail_screen().cars,"b")
            self.assertEqual([r["registered"] for r in batch.records()], ["2026-01-22"])
            other = replace(detail_screen().cars[0],code="87654321")
            batch.add([other],"c")
            self.assertEqual(len(batch.records()),3)

    def test_no_sharing(self):
        self.assertFalse(interpret([line("复制链接")],945,2048).cars)

    @patch("golden_fish.time.sleep")
    def test_android_details(self, sleep):
        for keyword in ("530li 领先型", "525i"):
            with tempfile.TemporaryDirectory() as directory:
                reader, phone = Mock(), Mock()
                reader.read.side_effect = [card_screen(), detail_screen()]
                batch = Batch(directory)
                scan(phone,reader,batch,1,keyword)
                if keyword == "525i":
                    phone.open_photo.assert_not_called()
                    phone.run.assert_not_called()
                else:
                    phone.open_photo.assert_called_once()
                    phone.run.assert_called_once_with("shell","input","keyevent","KEYCODE_BACK")
                    self.assertEqual(batch.records()[0]["registered"],"2026-01-22")

    @patch("golden_fish.time.sleep")
    def test_abort_on_wrong_detail(self, sleep):
        with tempfile.TemporaryDirectory() as directory:
            reader, phone = Mock(), Mock()
            reader.read.side_effect = [card_screen(), detail_screen("2024-01-01")]
            batch = Batch(directory)
            with self.assertRaisesRegex(RuntimeError,"不匹配"):
                scan(phone,reader,batch,2,"530Li")
            phone.swipe.assert_not_called()
            phone.run.assert_not_called()
            self.assertFalse(batch.records()[0]["detail"])


if __name__ == "__main__":
    unittest.main()
