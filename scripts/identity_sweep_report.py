#!/usr/bin/env python3
"""The ONE report of the sweep of the answers of the import (SPEC 51.5): collects ``part1.json`` ... ``part12.json`` that the parts write into ``IDENTITY_SWEEP_REPORT_DIR`` and prints the totals, the table by part and the violations.

    IDENTITY_SWEEP_REPORT_DIR=<folder> scripts/test_fast.sh tests/test_import_identity_sweep_p*_pg.py
    python3 scripts/identity_sweep_report.py <folder>

Exit code 0 = twelve parts present, no violation, the whole is at least the size of 28.5 (300 scenarios, 1500 paths, 30 races of every kind of 43.3, 12 cases of every kind of the obstacle that is gone, the answers «Новый» and «строка N» of the rule (л) reached the repeat - 58.1; the exact numbers of every part are checked by the test of the part, 58.2)."""
import json
import sys
from collections import defaultdict
from pathlib import Path

RACES = ("lesson", "seats", "group_archived", "candidate_archived", "candidate_moved")
GONE = ("lesson", "seat")


def main(folder: str) -> int:
    parts = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(folder).glob("part*.json"))]
    total = defaultdict(int)
    print("часть | сценариев | путей | записей | предпросмотров | перестановок | гонок | исчезло | секунд | нарушений")
    for p in parts:
        s = p["stats"]
        for k, v in s.items():
            total[k] += v
        print(f"{p['part']} | {s.get('scenarios', 0)} | {s.get('paths', 0)} | {s.get('commits', 0)} | {s.get('previews', 0)} | {s.get('permuted', 0)} | {sum(s.get('race_' + k, 0) for k in RACES)} | {sum(s.get('gone_' + k, 0) for k in GONE)} | {s.get('seconds', 0)} | {len(p['violations'])}")
    bad = sum(len(p["violations"]) for p in parts)
    print(f"ВСЕГО: частей {len(parts)}, сценариев {total['scenarios']}, путей {total['paths']}, записей {total['commits']}, предпросмотров {total['previews']}, перестановок {total['permuted']}, "
          f"гонок {sum(total['race_' + k] for k in RACES)} ({', '.join(k + ' ' + str(total['race_' + k]) for k in RACES)}), препятствие исчезло ({', '.join(k + ' ' + str(total['gone_' + k]) for k in GONE)}), "
          f"«л»: «Новый» дошёл до повторной записи {total['л_kept_new']}, «строка N» {total['л_kept_row']}, обрыв записи {total['л_cut']} (точка обрыва не достигнута {total['л_cut_missed']}), сосед сдвинул ученика {total['л_neighbour']}, сценариев без пути ответов {total['no_paths']}, "
          f"«г»: нажатий массовых кнопок {total['г_buttons']}, «м»: записей со старыми ответами {total['м_writes']} (отказов {total['м_refused']}, принято {total['м_accepted']}), «д»: вопросов повтора вне пяти видов оставлено под счётчиком 0 (счётчик убран, 64), нарушений {bad}")
    for p in parts:
        for v in p["violations"]:
            print(f"- [{v['rule']}] {v['text']} | {v['scenario']} | {v['path']}")
    big = len(parts) == 12 and total["scenarios"] >= 300 and total["paths"] >= 1500 and all(total["race_" + k] >= 30 for k in RACES) and all(total["gone_" + k] >= 12 for k in GONE) and total["г_buttons"] > 0 and total["л_kept_new"] > 0 and total["л_kept_row"] > 0 and total["м_refused"] > 0 and total["м_accepted"] > 0
    if not big:
        print("МАЛО: меньше двенадцати частей или меньше размера 28.5")
    return 0 if big and bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
