import gzip
import unittest

from ps32java.nbt import (Byte, ByteArray, Compound, Double, Int, IntArray, List,
                             Long, Short, TAG_COMPOUND)
from ps32java.nbt.reader import NbtError, load_nbt, read_nbt
from ps32java.nbt.writer import write_gzip, write_nbt


class NbtTests(unittest.TestCase):
    def sample(self):
        return Compound(b=Byte(-3), s=Short(300), i=Int(-70000), l=Long(1 << 40),
                        d=Double(1.5), name="héllo", arr=ByteArray(b"\x00\xff"),
                        ints=IntArray([1, -2]), lst=List([Compound(x=Int(1))], elem_type=TAG_COMPOUND),
                        empty=List([], elem_type=0))

    def test_round_trip_preserves_values_and_types(self):
        name, v = load_nbt(write_nbt(self.sample(), "root"))
        self.assertEqual(name, "root")
        self.assertEqual(v, self.sample())
        for k, cls in (("b", Byte), ("s", Short), ("i", Int), ("l", Long)):
            self.assertIs(type(v[k]), cls)

    def test_known_bytes(self):
        raw = bytes([10, 0, 0, 1, 0, 1, ord("a"), 5, 0])
        self.assertEqual(write_nbt(Compound(a=Byte(5)), ""), raw)
        self.assertEqual(read_nbt(raw)[1]["a"], 5)

    def test_gzip_and_zlib_detected(self):
        c = self.sample()
        self.assertEqual(load_nbt(write_gzip(c))[1], c)
        import zlib
        self.assertEqual(load_nbt(zlib.compress(write_nbt(c)))[1], c)

    def test_truncated_data_raises_nbt_error(self):
        raw = write_nbt(self.sample())
        for cut in (1, 5, len(raw) // 2, len(raw) - 1):
            with self.assertRaises(NbtError):
                read_nbt(raw[:cut])

    def test_bad_tag_and_negative_length(self):
        with self.assertRaises(NbtError):
            read_nbt(bytes([10, 0, 0, 99, 0, 1, 97, 0]))
        with self.assertRaises(NbtError):
            read_nbt(bytes([10, 0, 0, 7, 0, 1, 97, 0xFF, 0xFF, 0xFF, 0xFF, 0]))

    def test_corrupt_gzip(self):
        with self.assertRaises(NbtError):
            load_nbt(gzip.compress(b"x")[:-4])


if __name__ == "__main__":
    unittest.main()
