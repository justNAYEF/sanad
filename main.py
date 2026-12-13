"""سند - الخادم (الفرز الأولي PHQ-9 + GAD-7، والمساعد، وتقديم صفحات الواجهة)
تشغيل محلي:  python -m uvicorn main:app --reload
على الاستضافة:  uvicorn main:app --host 0.0.0.0 --port $PORT
"""
import os
import time
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from chat_logic import reply_for

app = FastAPI(title="سند - الدعم النفسي الأولي")
app.add_middleware(CORSMiddleware, allow_origins=["*"],  # غيّرها عند النشر
                   allow_methods=["*"], allow_headers=["*"])


# ---- حماية بسيطة من الإفراط في الطلبات (٦٠ طلباً في الدقيقة لكل عنوان) ----
_hits: dict = {}
LIMIT, WINDOW = 60, 60


@app.middleware("http")
async def rate_limit(request: Request, call_next):
    if request.url.path.startswith("/api/"):
        fwd = request.headers.get("x-forwarded-for", "")
        ip = fwd.split(",")[0].strip() or (request.client.host if request.client else "?")
        now = time.time()
        if len(_hits) > 5000:
            _hits.clear()
        recent = [t for t in _hits.get(ip, []) if now - t < WINDOW]
        if len(recent) >= LIMIT:
            return JSONResponse({"detail": "too many requests"}, status_code=429)
        recent.append(now)
        _hits[ip] = recent
    return await call_next(request)

# الترجمة العربية مبدئية: يجب مراجعتها من مختص أو استخدام نسخة معتمدة
OPTIONS = ["أبداً", "عدة أيام", "أكثر من نصف الأيام", "تقريباً كل يوم"]

PHQ9 = [
    "قلة الاهتمام أو المتعة في فعل الأشياء",
    "الشعور بالإحباط أو الحزن أو اليأس",
    "صعوبة في النوم أو النوم أكثر من اللازم",
    "الشعور بالتعب أو قلة الطاقة",
    "ضعف الشهية أو الإفراط في الأكل",
    "الشعور بسوء تجاه نفسك أو أنك فاشل أو خذلت نفسك أو أسرتك",
    "صعوبة في التركيز على الأشياء",
    "بطء ملحوظ في الحركة أو الكلام، أو العكس: توتر وحركة زائدة",
    "أفكار بأنك ستكون أفضل حالاً لو لم تكن موجوداً، أو أفكار بإيذاء نفسك",
]
GAD7 = [
    "الشعور بالعصبية أو القلق أو التوتر",
    "عدم القدرة على إيقاف القلق أو السيطرة عليه",
    "القلق الزائد بشأن أمور مختلفة",
    "صعوبة في الاسترخاء",
    "التململ لدرجة صعوبة الجلوس بهدوء",
    "الانزعاج أو العصبية بسهولة",
    "الخوف من أن شيئاً سيئاً قد يحدث",
]

EMERGENCY = {"الإسعاف": "997", "الطوارئ الموحد": "911", "مركز الصحة الموحد": "937"}  # تحقق منها قبل النشر


def level_phq9(s: int) -> str:
    return ("minimal" if s <= 4 else "mild" if s <= 9 else "moderate" if s <= 14
            else "moderately_severe" if s <= 19 else "severe")


def level_gad7(s: int) -> str:
    return "minimal" if s <= 4 else "mild" if s <= 9 else "moderate" if s <= 14 else "severe"


class Answers(BaseModel):
    phq9: list[int]  # 9 إجابات، كل واحدة 0-3
    gad7: list[int]  # 7 إجابات، كل واحدة 0-3


def valid(xs: list[int], n: int) -> bool:
    return len(xs) == n and all(0 <= x <= 3 for x in xs)


@app.get("/api/questions")
def questions():
    return {"options": OPTIONS, "phq9": PHQ9, "gad7": GAD7}


@app.post("/api/screen")
def screen(a: Answers):
    if not valid(a.phq9, 9) or not valid(a.gad7, 7):
        raise HTTPException(400, "عدد الإجابات أو قيمها غير صحيحة")

    p, g = sum(a.phq9), sum(a.gad7)
    lp, lg = level_phq9(p), level_gad7(g)

    # قاعدة الأمان: أي إجابة على السؤال 9 تعني تنبيهاً عاجلاً
    crisis = a.phq9[8] > 0 or lp == "severe" or lg == "severe"

    if crisis:
        route = "urgent"
    elif lp in ("moderate", "moderately_severe") or lg == "moderate":
        route = "see_specialist"
    elif lp == "mild" or lg == "mild":
        route = "self_help"
    else:
        route = "wellbeing"

    return {
        "scores": {"phq9": p, "gad7": g},
        "levels": {"phq9": lp, "gad7": lg},
        "route": route,
        "show_emergency": crisis,
        "emergency_contacts": EMERGENCY if crisis else {},
        "disclaimer": "هذا فرز أولي وليس تشخيصاً طبياً.",
    }


# ---------------- الخطوة 3: المساعد ----------------
class Msg(BaseModel):
    role: str
    content: str


class ChatIn(BaseModel):
    messages: list[Msg]


@app.post("/api/chat")
def chat(c: ChatIn):
    msgs = [{"role": m.role, "content": m.content[:1000]}
            for m in c.messages[-20:] if m.role in ("user", "assistant")]
    if not msgs or msgs[-1]["role"] != "user" or not msgs[-1]["content"].strip():
        raise HTTPException(400, "الرسالة فارغة")
    reply, crisis = reply_for(msgs)
    return {
        "reply": reply,
        "show_emergency": crisis,
        "emergency_contacts": EMERGENCY if crisis else {},
        "mode": "demo",
    }


# ---------------- صفحات الواجهة (لتعمل من رابط واحد على كل الأجهزة) ----------------
BASE = os.path.dirname(os.path.abspath(__file__))
PAGES = {"home.html", "index.html", "chat.html"}


@app.get("/")
def root():
    return FileResponse(os.path.join(BASE, "home.html"))


@app.get("/{page}.html")
def page(page: str):
    name = page + ".html"
    if name not in PAGES:
        raise HTTPException(404, "not found")
    return FileResponse(os.path.join(BASE, name))
