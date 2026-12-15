# -*- coding: utf-8 -*-
"""加密模块：可替换的 Provider 结构。

当前默认实现 SimpleCipher（混淆级），只保证密文直接打开是乱码。
后续新增算法（例如 AES）时：
  1. 继承 CipherProvider，实现 derive_key / encrypt_stream / decrypt_stream /
     encrypt_bytes / decrypt_bytes / verify_stream / verify_matches_source；
  2. 分配新的 id，注册到 PROVIDERS；
  3. 文件头记录算法 id，读取时按 id 选择 provider；
  4. 提供批量重加密迁移。
"""

import os
import struct
import zlib

MAGIC = b"DSP1"
ALG_SIMPLE = 1
HEADER = struct.Struct(">4sBBHQI")   # magic | alg | version | reserved | size | crc32
CHUNK = 8 * 1024 * 1024
VERIFY_TOKEN = b"DOCSPIRIT:VERIFY:TOKEN"


class CipherError(Exception):
    pass


class SimpleKey:
    """由密码派生的分块替换表（SimpleCipher 专用）。"""

    def __init__(self, password):
        self.seed = self._seed(password)
        self.perm = self._permutation(self.seed)
        self.inv = self._inverse(self.perm)

    @staticmethod
    def _seed(password):
        value = 0x811C9DC5
        for byte in password.encode("utf-8"):
            value = ((value ^ byte) * 0x01000193) & 0xFFFFFFFF
            value = ((value << 13) | (value >> 19)) & 0xFFFFFFFF
        return value

    @staticmethod
    def _permutation(seed):
        table = list(range(256))
        state = seed & 0xFFFFFFFF
        for i in range(255, 0, -1):
            state = (state * 1664525 + 1013904223) & 0xFFFFFFFF
            j = (state >> 8) % (i + 1)
            table[i], table[j] = table[j], table[i]
        return bytes(table)

    @staticmethod
    def _inverse(table):
        inverse = bytearray(256)
        for index, value in enumerate(table):
            inverse[value] = index
        return bytes(inverse)

    def tables(self, chunk_index):
        offset = (self.seed ^ ((chunk_index * 0x9E3779B1) & 0xFFFFFFFF)) & 0xFF
        encrypt = bytes((self.perm[b] ^ offset) for b in range(256))
        decrypt = bytes(self.inv[c ^ offset] for c in range(256))
        return encrypt, decrypt


class CipherProvider:
    """加密算法接口。新增算法时实现以下方法并注册。"""

    id = 0
    name = ""
    chunk_size = CHUNK

    def derive_key(self, password):
        raise NotImplementedError

    def encrypt_stream(self, src, dst_path, key):
        """src 可以是文件路径，也可以是带 read() 的文件对象。"""
        raise NotImplementedError

    def decrypt_stream(self, src_path, dst_path, key):
        raise NotImplementedError

    def encrypt_bytes(self, data, key):
        raise NotImplementedError

    def decrypt_bytes(self, blob, key):
        raise NotImplementedError

    def verify_stream(self, src_path, key):
        """校验密文自身完整性，不解密到磁盘。"""
        raise NotImplementedError

    def verify_matches_source(self, enc_path, source_path, key):
        """解密并与源文件逐字节比较。"""
        raise NotImplementedError


class SimpleCipher(CipherProvider):
    id = ALG_SIMPLE
    name = "simple"

    def derive_key(self, password):
        return SimpleKey(password)

    def encrypt_stream(self, src, dst_path, key):
        """加密路径或文件对象，返回 {size, crc}；不落明文临时文件。"""
        tmp_path = dst_path + ".tmp"
        close_source = not hasattr(src, "read")
        source = open(src, "rb") if close_source else src
        crc = 0
        size = 0
        try:
            with open(tmp_path, "wb") as out:
                out.write(b"\0" * HEADER.size)
                index = 0
                while True:
                    chunk = source.read(self.chunk_size)
                    if not chunk:
                        break
                    size += len(chunk)
                    crc = zlib.crc32(chunk, crc)
                    encrypt, _ = key.tables(index)
                    out.write(chunk.translate(encrypt))
                    index += 1
                out.seek(0)
                out.write(HEADER.pack(MAGIC, self.id, 1, 0, size, crc & 0xFFFFFFFF))
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp_path, dst_path)
            return {"size": size, "crc": crc & 0xFFFFFFFF}
        except Exception:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            raise
        finally:
            if close_source:
                source.close()

    def decrypt_stream(self, src_path, dst_path, key):
        with open(src_path, "rb") as src:
            head = src.read(HEADER.size)
            if len(head) != HEADER.size:
                raise CipherError("文件头损坏")
            magic, alg, _version, _reserved, size, crc = HEADER.unpack(head)
            if magic != MAGIC:
                raise CipherError("不是本工具的加密文件")
            if alg != self.id:
                raise CipherError("文件算法（%s）与当前加密模块（%s）不一致" % (alg, self.id))
            total = 0
            calc = 0
            index = 0
            out = open(dst_path, "wb")
            try:
                while True:
                    chunk = src.read(self.chunk_size)
                    if not chunk:
                        break
                    total += len(chunk)
                    _, decrypt = key.tables(index)
                    plain = chunk.translate(decrypt)
                    calc = zlib.crc32(plain, calc)
                    out.write(plain)
                    index += 1
                out.flush()
                os.fsync(out.fileno())
            finally:
                out.close()
            if total != size or (calc & 0xFFFFFFFF) != crc:
                try:
                    os.remove(dst_path)
                except OSError:
                    pass
                raise CipherError("解密失败：密码错误或文件已损坏")

    def verify_stream(self, src_path, key):
        """只校验密文自身能否按 CRC 完整解密，不落盘明文。"""
        try:
            with open(src_path, "rb") as src:
                head = src.read(HEADER.size)
                if len(head) != HEADER.size:
                    return False
                magic, alg, _version, _reserved, size, crc = HEADER.unpack(head)
                if magic != MAGIC or alg != self.id:
                    return False
                total = 0
                calc = 0
                index = 0
                while True:
                    chunk = src.read(self.chunk_size)
                    if not chunk:
                        break
                    total += len(chunk)
                    _, decrypt = key.tables(index)
                    plain = chunk.translate(decrypt)
                    calc = zlib.crc32(plain, calc)
                    index += 1
                return total == size and (calc & 0xFFFFFFFF) == crc
        except (OSError, struct.error):
            return False

    def verify_matches_source(self, enc_path, source_path, key):
        """流式解密并与源文件逐字节比较；用于删除源文件前的安全检查。"""
        try:
            with open(enc_path, "rb") as enc, open(source_path, "rb") as src:
                head = enc.read(HEADER.size)
                if len(head) != HEADER.size:
                    return False
                magic, alg, _version, _reserved, size, crc = HEADER.unpack(head)
                if magic != MAGIC or alg != self.id:
                    return False
                total = 0
                calc = 0
                index = 0
                while True:
                    chunk = enc.read(self.chunk_size)
                    if not chunk:
                        break
                    total += len(chunk)
                    _, decrypt = key.tables(index)
                    plain = chunk.translate(decrypt)
                    if src.read(len(plain)) != plain:
                        return False
                    calc = zlib.crc32(plain, calc)
                    index += 1
                if src.read(1):
                    return False
                return total == size and (calc & 0xFFFFFFFF) == crc
        except (OSError, struct.error):
            return False

    def encrypt_bytes(self, data, key):
        payload = bytearray()
        index = 0
        for offset in range(0, len(data), self.chunk_size):
            encrypt, _ = key.tables(index)
            payload += data[offset:offset + self.chunk_size].translate(encrypt)
            index += 1
        header = HEADER.pack(MAGIC, self.id, 1, 0, len(data), zlib.crc32(data) & 0xFFFFFFFF)
        return header + bytes(payload)

    def decrypt_bytes(self, blob, key):
        if len(blob) < HEADER.size:
            raise CipherError("加密数据损坏")
        magic, alg, _version, _reserved, size, crc = HEADER.unpack_from(blob, 0)
        if magic != MAGIC:
            raise CipherError("加密数据格式不支持")
        if alg != self.id:
            raise CipherError("加密数据算法不匹配")
        payload = blob[HEADER.size:]
        if len(payload) != size:
            raise CipherError("加密数据长度不符")
        out = bytearray()
        index = 0
        for offset in range(0, len(payload), self.chunk_size):
            _, decrypt = key.tables(index)
            out += payload[offset:offset + self.chunk_size].translate(decrypt)
            index += 1
        if (zlib.crc32(bytes(out)) & 0xFFFFFFFF) != crc:
            raise CipherError("密码错误")
        return bytes(out)


PROVIDERS = {SimpleCipher.id: SimpleCipher()}


def get_provider(alg_id):
    provider = PROVIDERS.get(int(alg_id))
    if provider is None:
        raise CipherError("不支持的加密算法编号：%s" % alg_id)
    return provider


def default_provider():
    return PROVIDERS[ALG_SIMPLE]


def read_header(path):
    """读取并校验加密文件头，返回大小/算法等信息。"""
    with open(path, "rb") as handle:
        head = handle.read(HEADER.size)
    if len(head) != HEADER.size:
        raise CipherError("文件头损坏")
    magic, alg, version, reserved, size, crc = HEADER.unpack(head)
    if magic != MAGIC:
        raise CipherError("不是本工具的加密文件")
    return {
        "alg": alg,
        "version": version,
        "reserved": reserved,
        "size": size,
        "crc": crc,
    }
