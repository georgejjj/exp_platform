"""Local ASGI regression tests. Every test runs on its own disposable database."""
import asyncio
import csv
import io
import random
import tempfile
import unittest
from collections import Counter

from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.race_car import _generate_obstacle_sequence, _seed_for_participant
from app.database import Base, get_db
from app.main import app
from app.models import (
    EventLog, PortfolioSnapshot, PriceSequence, Questionnaire, RaceCarGameSession,
    QuestionnaireResponse, Researcher, TradeAction, TradingSession,
)
from app.utils.security import create_access_token


class ExperimentFlow(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{tmp.name}/test.db")
        self.addAsyncCleanup(self.engine.dispose)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async def database():
            async with self.sessions() as db:
                yield db

        app.dependency_overrides[get_db] = database
        self.addCleanup(app.dependency_overrides.pop, get_db)
        self.client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/")
        self.addAsyncCleanup(self.client.aclose)
        async with self.sessions() as db:
            user = Researcher(username="test", hashed_password="unused")
            db.add(user)
            await db.commit()
            self.admin = self.auth(create_access_token({"type": "researcher", "sub": user.id}))
        self.exp = await self.call("admin/experiments", self.admin, {"name": "测试", "code": "LOCAL"})
        self.path = "admin/experiments/" + self.exp["id"]
        await self.call(self.path, self.admin, {"status": "active"}, method="PUT")

    @staticmethod
    def auth(token):
        return {"Authorization": "Bearer " + token}

    async def call(self, path, headers=None, data=None, *, method=None, status=200):
        r = await self.client.request(method or ("POST" if data is not None else "GET"),
                                      path, headers=headers, json=data)
        self.assertEqual(r.status_code, status, f"{path} {r.text[:300]}")
        return r.json()

    async def join(self):
        return await self.call("auth/join", data={"experiment_code": "LOCAL"})

    async def profile(self):
        person = await self.join()
        h = self.auth(person["token"])
        await self.call("demographics", h, dict(gender="male", age_range="18-24",
                        education_level="master", investment_experience="none", risk_preference="moderate"))
        return person, h

    async def questionnaire(self, h, phase):
        url = f"questionnaire/{phase}"
        q = await self.call(url, h)
        self.assertEqual(len(q["questions"]), 5)
        body = {"questionnaire_id": q["questionnaire_id"]}
        for item in q["questions"]:
            await self.call(url + "/answer", h, {**body, "question_id": item["id"], "selected_option": "B"})
        result = await self.call(url + "/complete", h, body)
        self.assertEqual(result["total_questions"], 5)
        return result

    async def ready(self):
        person, h = await self.profile()
        await self.questionnaire(h, "pre_test")
        game = await self.call("racecar/start", h, {})
        for i in range(10):
            body = dict(prediction="L", session_id=game["session_id"], current_index=i)
            await self.call("racecar/predict", h, body)
            if i == 0:
                await self.call("racecar/predict", h, body, status=409)
        result = await self.call("racecar/complete", h, {})
        self.assertEqual(result, await self.call("racecar/result", h))
        return person, h

    async def test_balanced_concurrent_join(self):
        people = await asyncio.gather(*(self.join() for _ in range(100)))
        self.assertEqual(sorted(Counter(p["group"] for p in people).values()), [25] * 4)
        page = await self.call(self.path + "/participants?limit=15&offset=5", self.admin)
        self.assertEqual(len(page), 15)
        self.assertEqual((await self.call("admin/experiments", self.admin))[0]["participant_count"], 100)

    async def test_template_changes_and_freeze(self):
        await self.call(self.path, self.admin, {"status": "draft"}, method="PUT")
        await self.call(self.path, self.admin, {"config": {"total_periods": 7}}, method="PUT")
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(PriceSequence)), 20)
        await self.call(self.path, self.admin, {"status": "active"}, method="PUT")
        await self.join()
        await self.call(self.path, self.admin, {"config": {"total_periods": 8}}, method="PUT", status=409)

    async def test_invalid_and_duplicate_answers(self):
        _, h = await self.profile()
        path = "questionnaire/pre_test"
        q = await self.call(path, h)
        body = {"questionnaire_id": q["questionnaire_id"]}
        ans = {**body, "question_id": q["questions"][0]["id"], "selected_option": "B"}
        await self.call(path + "/answer", h, {**ans, "selected_option": "XYZ"}, status=400)
        await self.call("questionnaire/post_test/answer", h, ans, status=409)
        a, b = await asyncio.gather(*(self.call(path + "/answer", h, ans) for _ in range(2)))
        self.assertEqual(a, b)
        await self.call(path + "/answer", h, {**ans, "selected_option": "A"}, status=409)
        await self.call(path + "/complete", h, body, status=409)
        self.assertEqual((await self.call(path, h))["answered_ids"], ["q1"])
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(QuestionnaireResponse)), 1)

    async def test_no_streak_uses_only_cognitive_score_and_keeps_original_sequence(self):
        _, h = await self.profile()
        pre = await self.questionnaire(h, "pre_test")
        game = await self.call("racecar/start", h, {})
        async with self.sessions() as db:
            session = await db.get(RaceCarGameSession, game["session_id"])
            session.obstacle_sequence = list("LR" * 5)
            await db.commit()
        for i in range(10):
            await self.call("racecar/predict", h, dict(prediction="L", session_id=game["session_id"], current_index=i))
        response = await self.call("racecar/complete", h, {})
        self.assertIsNone(response["fallacy_score"])
        self.assertEqual(response["combined_score"], 100 - pre["score"])
        self.assertEqual((response["cognitive_weight"], response["behavioral_weight"]), (1, 0))

    async def test_incomplete_materials_block_activation(self):
        await self.call(self.path, self.admin, {"status": "draft"}, method="PUT")
        async with self.sessions() as db:
            await db.delete(await db.scalar(select(Questionnaire).limit(1)))
            await db.commit()
        await self.call(self.path, self.admin, {"status": "active"}, method="PUT", status=409)

    async def test_export_multiple_batches(self):
        from app.services.data_exporter import export_csv
        user = await self.join()
        async with self.sessions() as db:
            db.add_all([EventLog(participant_id=user["participant_id"], event_type="test",
                                 data={"index": i}) for i in range(2001)])
            await db.commit()
            chunks = [block async for block in export_csv("events", self.exp["id"], db)]
        self.assertEqual(len(chunks), 3)
        self.assertEqual(b"".join(chunks).count(b"\xef\xbb\xbf"), 1)
        rows = list(csv.reader(io.StringIO(b"".join(chunks).decode("utf-8-sig"))))
        self.assertEqual(len(rows), 2002)
        self.assertEqual(len({r[4] for r in rows[1:]}), 2001)

    async def test_concurrent_actions_and_early_settlement(self):
        _, h = await self.ready()
        a, b = await asyncio.gather(*(self.call("trading/start", h, {"round_num": 1}) for _ in range(2)))
        self.assertEqual(a["session_id"], b["session_id"])
        sid = a["session_id"]
        await self.call("trading/complete", h, {"session_id": sid}, status=409)
        body = dict(session_id=sid, period=0, stock_symbol="A", action="hold")
        responses = await asyncio.gather(*(self.client.post("trading/action", headers=h, json=body) for _ in range(2)))
        self.assertEqual(sorted(r.status_code for r in responses), [200, 409])
        async with self.sessions() as db:
            for model, count in [(TradingSession, 1), (TradeAction, 1), (PortfolioSnapshot, 2)]:
                self.assertEqual(await db.scalar(select(func.count()).select_from(model)), count)

    async def trade(self, h, rnd, guided):
        state = await self.call("trading/start", h, {"round_num": rnd})
        sid = state["session_id"]
        for period in range(22):
            self.assertEqual(state["current_period"], period)
            self.assertEqual(len(state["price_history"]), period + 1)
            key = dict(session_id=sid, period=period, stock_symbol="A")
            action = {**key, "action": "buy" if period == 2 else "hold", "quantity": 100 if period == 2 else 0}
            if guided and period >= 2:
                if period == 2:
                    await self.call("trading/action", h, action, status=409)
                await self.call("trading/guidance-response", h, {**key, "predicted_up_prob": 0.5})
                if period == 2:
                    self.assertFalse((await self.call("trading/state", h))["guidance_required"])
            ack = await self.call("trading/action", h, action)
            state = ack["state"]
        self.assertTrue(ack["is_last_period"])
        self.assertEqual(state["total_value"], 96094 if rnd == 1 else 97424)
        await self.call("trading/action", h, {**action, "period": 22}, status=409)
        settled = await self.call("trading/complete", h, {"session_id": sid})
        self.assertEqual(settled["final_portfolio_value"], state["total_value"])
        self.assertEqual(settled, await self.call(f"trading/settlement/{rnd}", h))
        self.assertEqual(settled, await self.call("trading/complete", h, {"session_id": sid}))

    async def test_query_budget_and_no_price_leak(self):
        _, h = await self.ready()
        queries = []
        event.listen(self.engine.sync_engine, "before_cursor_execute",
                     lambda c, cur, sql, *args: queries.append(sql))
        state = await self.call("trading/start", h, {"round_num": 1})
        self.assertEqual(len(state["price_history"]), 1)
        for period in range(22):
            body = dict(session_id=state["session_id"], period=period, stock_symbol="A", action="hold")
            state = (await self.call("trading/action", h, body))["state"]
            self.assertEqual(len(state["price_history"]), period + 2)
        await self.call("trading/complete", h, {"session_id": state["session_id"]})
        self.assertLessEqual(len(queries), 169)
        await self.questionnaire(h, "post_test")
        queries.clear()
        await self.call("analysis/comprehensive", h)
        self.assertLessEqual(len(queries), 3)

    async def test_four_groups_end_to_end_and_exports(self):
        for _ in range(4):
            person, h = await self.ready()
            await self.trade(h, 1, False)
            await self.questionnaire(h, "post_test")
            await self.call("analysis/comprehensive", h)
            await self.call("education/content", h)
            await self.call("education/complete", h, {})
            guided = "guidance" in person["group"]
            await self.trade(h, 2, guided)
            self.assertEqual((await self.call("auth/me", h))["current_step"], "completed")
            result = await self.call("analysis/final-results", h)
            self.assertEqual(result["guidance_count"], 20 if guided else 0)
            self.assertEqual(result["had_guidance"], guided)
            await self.call("events/batch", h, {"events": [{"event_type": "test"}]})
        stats = await self.call(self.path + "/stats", self.admin)
        self.assertEqual((stats["completed"], stats["in_progress"]), (4, 0))
        queries = []
        event.listen(self.engine.sync_engine, "before_cursor_execute",
                     lambda c, cur, sql, *args: queries.append(sql) if sql.startswith("SELECT") else None)
        for kind, rows in [("trades", 176), ("questionnaires", 40), ("events", 4)]:
            queries.clear()
            response = await self.client.get(f"{self.path}/export/{kind}", headers=self.admin)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(len(queries), 2)  # researcher and one joined export
            self.assertEqual(len(list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))), rows + 1)


class Randomness(unittest.TestCase):
    def test_no_rejection_sampling(self):
        for i in range(50):
            rng = random.Random(_seed_for_participant(str(i)))
            expected = [rng.choice(["L", "R"]) for _ in range(10)]
            self.assertEqual(_generate_obstacle_sequence(str(i)), expected)
