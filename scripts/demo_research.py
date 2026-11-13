"""给体验账户生成示例研究报告（会调用模型、花费额度、计入该账户当天的研究次数）。

在服务器上运行（脚本不在镜像里，挂载进去；与网站共用数据卷里的数据库）：

    docker compose -f docker-compose.family.yml run --rm -T -v $PWD/scripts:/scripts:ro \
        --entrypoint python family /scripts/demo_research.py 600036 300750

每个代码一份完整研究，按顺序执行；报告出现在体验账户的「历史报告」里，附带一条示例追问。
用的是与网站相同的模型配置（.env 里的 FAMILY_*）。
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, "/app")

USERNAME = "demo_tester"
QUESTIONS = {
    "600036": "分红稳定吗？适合长期拿着收股息吗？",
    "300750": "现在的估值和主要风险是什么？",
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("codes", nargs="+", help="6 位股票代码")
    args = ap.parse_args()

    from family_app.database import repositories as repo
    from family_app.database.session import Database
    from family_app.market.quotes import QuoteService
    from family_app.research.config import load_model_choice
    from family_app.research.followup import ask_about_report, make_llm_invoke
    from family_app.research.runner import ResearchError, ResearchRunner
    from family_app.settings import load_settings

    settings = load_settings()
    db = Database.from_settings(settings)
    db.create_all()
    with db.session() as s:
        user = repo.get_user_by_username(s, USERNAME)
        if user is None:
            print(f"找不到账户 {USERNAME}，请先运行 seed_demo_account.py")
            return 1
        user_id = user.id

    models = load_model_choice()
    llm = make_llm_invoke(models)
    runner = ResearchRunner(
        db, settings, quotes=QuoteService(), models=models,
        answer_question=lambda stored, q: ask_about_report(llm, stored, q),
        start_worker=False,
    )
    print(f"模型：{models.provider} / 快速 {models.quick_model} / 深度 {models.deep_model}")
    failed = 0
    for code in args.codes:
        t0 = time.time()
        try:
            job = runner.submit(user_id, code, question=QUESTIONS.get(code, ""))
        except ResearchError as e:
            print(f"{code}：提交失败：{e}")
            failed += 1
            continue
        print(f"{code} {job.stock_name}：开始研究（报告 #{job.report_id}）…", flush=True)
        runner.run_job(job)
        with db.session() as s:
            r = repo.get_report(s, user_id, job.report_id)
            status, rating, missing, err = r.status, r.rating, r.missing_data_count, r.error_message
            n_q = len(repo.list_questions(s, user_id, job.report_id))
        mins = (time.time() - t0) / 60
        if status == "completed":
            print(f"{code} {job.stock_name}：完成，用时 {mins:.1f} 分钟，评级 {rating}，缺失数据 {missing} 项，追问 {n_q} 条")
        else:
            failed += 1
            print(f"{code} {job.stock_name}：未完成（{err}），用时 {mins:.1f} 分钟")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
