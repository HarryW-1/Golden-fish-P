import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from golden_fish import Phone, Reader, scan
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
        reader = Reader.__new__(Reader)
        reader.ocr = Mock(return_value=([line("请完成验证")], []))
        with self.assertRaisesRegex(RuntimeError, "验证"):
            reader(b"")

    @patch("golden_fish.time.sleep")
    def test_swipe_limits(self, sleep):
        for pages, cars, swipes in [(1, example(), 0), (5, [], 0), (5, example(), 1)]:
            with tempfile.TemporaryDirectory() as directory:
                phone = Mock()
                scan(phone, Mock(return_value=cars), Batch(Path(directory)), pages)
                self.assertEqual(phone.swipe.call_count, swipes)


if __name__ == "__main__":
    unittest.main()
