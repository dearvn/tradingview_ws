import csv

from server import ivhistory as ivh


def test_history_picks_nearest_expiry_and_rank(tmp_path, monkeypatch):
    monkeypatch.setattr(ivh, "DIR", str(tmp_path))
    path = ivh._file("CME_MINI:ES1!")
    import time
    now = int(time.time())
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(ivh.COLS)
        for i, iv in enumerate([0.10, 0.20, 0.15]):
            w.writerow([now - 300 * (3 - i), 7300, "3d", 20261130, 2.5, iv, 100])
            w.writerow([now - 300 * (3 - i), 7300, "7d", 20261204, 6.5, 0.5, 200])
    h = ivh.IVHistory.__new__(ivh.IVHistory)
    out = h.history("CME_MINI:ES1!", days=1)
    assert [p["iv"] for p in out["points"]] == [0.10, 0.20, 0.15]
    assert round(out["rank"]) == 50
