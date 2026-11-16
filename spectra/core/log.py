"""处理日志：结构化记录每一步操作，可导出 TXT / JSON / CSV。

输出格式与 v1 ProcessingLog 保持兼容（TXT 的 [001] 行、JSON 的 entries 结构、
CSV 的列顺序都一样），这样旧日志文件/旧复现脚本仍然可用。
struct 化之后撤销只需要把对应 LogEntry.undone 置 True，不再操作裸 dict。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime

# CSV 导出的列（顺序与 v1 export_log 完全一致）
CSV_HEADER = ["序号", "时间", "操作", "说明", "对象", "参数", "已撤销"]


@dataclass
class LogEntry:
    """一条处理记录。targets 是 [{"name","path"}]，params 是动作参数（复现用）。"""

    time: str
    action: str
    detail: str = ""
    targets: list[dict] = field(default_factory=list)
    params: dict = field(default_factory=dict)
    undone: bool = False


class ProcessingLog:
    """记录对光谱做过的每一步处理，可导出为日志文件或复现脚本。"""

    def __init__(self):
        self.entries: list[LogEntry] = []
        self.started = datetime.now()
        self.file_path: str | None = None  # 自动追加写入的日志文件
        self.auto_file = False

    # ---------------------------------------------------------------- 记录
    def add(self, action, detail="", targets=None, params=None) -> LogEntry:
        """追加一条记录；打开了实时日志文件时同步追加写入该文件。"""
        entry = LogEntry(
            time=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            action=action,
            detail=detail,
            targets=list(targets or []),
            params=dict(params or {}),
        )
        self.entries.append(entry)
        if self.auto_file and self.file_path:
            try:
                with open(self.file_path, "a", encoding="utf-8") as f:
                    f.write(self.format_entry(len(self.entries), entry) + "\n")
            except Exception:
                # 实时写盘失败不应打断用户的处理流程（v1 同样静默），
                # 内存里的记录仍在，之后仍可手动导出。
                pass
        return entry

    def mark_undone(self, entry: LogEntry) -> None:
        """把某一步标记为已撤销；复现时这类步骤会被跳过。"""
        entry.undone = True

    # ---------------------------------------------------------------- 文本
    @staticmethod
    def format_entry(idx, e: LogEntry) -> str:
        """单条记录的多行文本（与 v1 的格式逐字符一致）。"""
        lines = [f"[{idx:03d}] {e.time}  {e.action}"]
        if e.detail:
            lines.append(f"       说明：{e.detail}")
        if e.targets:
            tgt = ", ".join(f"{t['name']}（{t.get('path') or '无源文件'}）" for t in e.targets)
            lines.append(f"       对象：{tgt}")
        if e.params:
            kv = ", ".join(f"{k}={v}" for k, v in e.params.items())
            lines.append(f"       参数：{kv}")
        if e.undone:
            lines.append("       （此步已被撤销，复现时自动跳过）")
        return "\n".join(lines)

    def header(self) -> str:
        return (
            "光谱处理日志\n"
            f"会话开始：{self.started:%Y-%m-%d %H:%M:%S}\n"
            f"导出时间：{datetime.now():%Y-%m-%d %H:%M:%S}\n"
            f"步骤总数：{len(self.entries)}\n"
            "复现方法：菜单「日志 → 生成复现脚本」，脚本会按顺序重放下列操作\n" + "=" * 72
        )

    def text(self) -> str:
        body = [self.format_entry(i, e) for i, e in enumerate(self.entries, 1)]
        return "\n".join([self.header()] + body + [""])

    # ---------------------------------------------------------------- 导出
    @staticmethod
    def _entry_dict(e: LogEntry) -> dict:
        """转成 v1 的裸 dict 结构（字段顺序也保持一致，便于 diff 旧日志）。"""
        d = {
            "time": e.time,
            "action": e.action,
            "detail": e.detail,
            "targets": list(e.targets),
            "params": dict(e.params),
        }
        if e.undone:
            # v1 只在撤销后才出现该键，这里保持一致，避免 JSON 多出大量 false
            d["undone"] = True
        return d

    def to_json(self) -> str:
        return json.dumps(
            {
                "started": self.started.strftime("%Y-%m-%d %H:%M:%S"),
                "exported": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "steps": len(self.entries),
                "entries": [self._entry_dict(e) for e in self.entries],
            },
            ensure_ascii=False,
            indent=2,
        )

    def to_csv_rows(self) -> list[list[str]]:
        """返回可直接 csv.writerows() 写出的全部行（**第一行是表头**）。"""
        rows = [list(CSV_HEADER)]
        for i, e in enumerate(self.entries, 1):
            rows.append(
                [
                    str(i),
                    e.time,
                    e.action,
                    e.detail,
                    "; ".join(f"{t['name']}|{t.get('path') or ''}" for t in e.targets),
                    json.dumps(e.params, ensure_ascii=False),
                    "是" if e.undone else "",
                ]
            )
        return rows
