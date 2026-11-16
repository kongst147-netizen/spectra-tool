"""跨 Python 版本的极小兼容层。

zip(..., strict=...) 是 3.10 才加的参数，这里给一个语义等价的实现。
"""

from __future__ import annotations

import itertools


def zip_strict(*iterables):
    """等价于 zip(..., strict=True)：长度不一致时抛 ValueError。

    仅用于"两个序列必须等长，否则就是数据坏了"的场景（例如读列、写 X-Y 对）。
    3.10+ 有内置 strict 参数；为了兼容 3.9 发行构建环境统一走这里。
    """
    sentinel = object()
    for row in itertools.zip_longest(*iterables, fillvalue=sentinel):
        if any(item is sentinel for item in row):
            raise ValueError("zip_strict(): 输入序列长度不一致")
        yield row
