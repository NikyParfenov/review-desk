"""The store is read from several threads: FastAPI runs each plain endpoint in its own."""
import threading

from review_desk.store import Store


def test_parallel_reads_do_not_mix(tmp_path):
    store = Store(tmp_path / "db.sqlite3")
    sizes = {1: 60, 2: 25, 3: 1}
    for repo_id, n in sizes.items():
        store.replace_mrs(repo_id, [{"iid": i, "repo": repo_id, "text": "x" * 500} for i in range(n)])
    problems = []

    def read(repo_id):
        for _ in range(300):
            try:
                rows = store.mrs(repo_id)
                if [(r["repo"], r["iid"]) for r in rows] != [(repo_id, i) for i in reversed(range(sizes[repo_id]))]:
                    problems.append(f"wrong rows for repo {repo_id}")
            except Exception as e:
                problems.append(f"{type(e).__name__}: {e}")

    threads = [threading.Thread(target=read, args=(1 + i % 3,)) for i in range(9)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not problems, f"{len(problems)} bad reads, e.g. {sorted(set(problems))[:6]}"
