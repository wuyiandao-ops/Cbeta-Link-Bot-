import json
import httpx
import os
import uuid
import sys
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from typing import List

# 從各個獨立模組引入功能
from local_search import perform_local_chat
from cbeta_client import CBETAClient
from tts_service import TTSService
from dict_manager import DictManager

# 強制控制台輸出為 UTF-8
sys.stdout.reconfigure(encoding='utf-8')

app = FastAPI(title="CBETA 圖書館導覽員大一統系統")

# 實例化各項服務
cbeta_client = CBETAClient()
tts_svc = TTSService(default_voice="zh-TW-HsiaoChenNeural")
dict_mgr = DictManager("user_pronunciation.json")

os.makedirs("static", exist_ok=True)
CACHE_DIR = "cache"
os.makedirs(CACHE_DIR, exist_ok=True)
app.mount("/static", StaticFiles(directory="static"), name="static")

# ================= 資料模型 =================
class ChatMessage(BaseModel):
    role: str
    content: str

class LocalChatRequest(BaseModel):
    query: str
    history: List[ChatMessage] = []

class BotChatRequest(BaseModel):
    query: str

class CacheData(BaseModel):
    query: str
    bot_result: str
    api_result: str
    local_result: str
    synthesis_result: str
    audio_url: str

class TTSRequest(BaseModel):
    text: str
    voice: str = "zh-TW-HsiaoChenNeural"
    rate: str = "+0%"

class DictEntry(BaseModel):
    original: str
    phonetic: str

# ================= 網頁路由 =================
@app.get("/")
def index_page():
    return FileResponse("static/search.html")

@app.get("/dict")
def dict_page():
    return FileResponse("static/index.html")

# ================= 1. CBETA-API (DILA 官方雲端 LLM) =================
async def fetch_cbeta_ai_response(question: str) -> str:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Origin": "https://cbetaonline.dila.edu.tw",
        "Referer": "https://cbetaonline.dila.edu.tw/",
        "Content-Type": "application/json",
    }
    async with httpx.AsyncClient(timeout=60.0, headers=headers) as client:
        chunks = []
        async with client.stream(
            "GET", "https://cbss.dila.edu.tw/rag/retrieve/",
            params={"q": question, "stream": "1", "cache": "0", "rows": "20", "start": "0"}
        ) as r1:
            async for line in r1.aiter_lines():
                parts = line.split("data: ")
                for part in parts:
                    part = part.strip()
                    if not part: continue
                    try: chunks.append(json.loads(part))
                    except: continue

        if not chunks: return "抱歉，找不到相關經文，無法產生 AI 回答。"

        payload = {"query": question, "lang": "zh", "chunks": chunks}
        full_text = ""
        done = False
        in_link = False

        async with client.stream(
            "POST", "https://cbetaonline.dila.edu.tw/cbss/llmStream.php", json=payload
        ) as r2:
            async for line in r2.aiter_lines():
                if done: break
                parts = line.split("data: ")
                for part in parts:
                    part = part.strip()
                    if not part: continue
                    try:
                        obj = json.loads(part)
                        t = obj.get("t")
                        if t == "done": done = True; break
                        if t == "start" and obj.get("tag") == "a": in_link = True; continue
                        if t == "end" and in_link: in_link = False; continue
                        if t == "text" and not in_link:
                            data = obj.get("data")
                            if isinstance(data, str): full_text += data
                    except: continue

        return full_text.strip() if full_text else "AI 未回傳任何內容。"

# ================= 1. CBETA-bot (雲端 LLM 釋義) =================
@app.post("/api/cbeta_bot")
async def cbeta_bot(req: BotChatRequest):
    """【模式 1】呼叫 DILA 官方的 雲端 LLM"""
    if not req.query.strip():
        raise HTTPException(status_code=400, detail="請輸入關鍵字")
    try:
        answer = await fetch_cbeta_ai_response(req.query)
        return {"answer": answer}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ================= 2. CBETA-API (經卷書目檢索) =================
@app.post("/api/cbeta_api")
async def cbeta_api(req: BotChatRequest):
    """【模式 2】直接回傳前三名結果與卷數，例如 T0004-002"""
    if not req.query.strip():
        raise HTTPException(status_code=400, detail="請輸入關鍵字")
    try:
        top_3 = await cbeta_client.search_top_3(req.query)
        if not top_3:
            return {"answer": f"沒有找到與「{req.query}」相關的經文資料。"}
            
        answer = f"為您找到以下相關經卷：\n"
        for i, item in enumerate(top_3):
            answer += f"{i+1}. 【{item.get('work')}-{str(item.get('juan')).zfill(3)}】《{item.get('title')}》\n"
            
        return {"answer": answer}
    except Exception as e:
        return {"answer": f"連線至 CBETA 官方 API 發生錯誤（可能是伺服器繁忙或無回應），請稍後再試。"}

# ================= AI 總合導讀 =================
class SynthesizeRequest(BaseModel):
    query: str
    bot_result: str
    api_result: str
    local_result: str

@app.post("/api/synthesize")
async def synthesize(req: SynthesizeRequest):
    prompt = f"""你是一位專業的佛教導航助理。使用者搜尋了「{req.query}」。
我們從三個資料庫收集了以下資訊：

【Cbeta語意搜尋機器人】：
{req.bot_result}

【Cbeta-API書目檢索】：
{req.api_result}

【CBETA全文檢索】：
{req.local_result}

請將以上資訊進行總合，為使用者寫出一份約 300 字的導讀摘要。
要求：
1. 語氣親切專業。
2. 整合三方內容重點，給出連貫說明。絕對「不要」在句末加上資料庫名稱的括號（例如：不要寫出「(Cbeta語意搜尋機器人)」）。
3. 盡量使用條列式來呈現重點，並使用 Markdown 標示標題與粗體。
4. 若有提及書本編號 (如 T0251 等)，請自然融入導讀中推薦給使用者。
5. 【重要】直接結束在重點說明即可，不要寫任何客套或總結性的結尾廢話（例如「希望這能幫助您...」或「這些資源將幫助您...」）。
6. 總字數約 300 字以內，全程使用「繁體中文」。"""
    
    payload = {"model": "qwen2.5:7b", "prompt": prompt, "stream": False, "options": {"temperature": 0.5}}
    async with httpx.AsyncClient(timeout=120.0) as client:
        try:
            response = await client.post("http://localhost:11434/api/generate", json=payload)
            response.raise_for_status()
            qwen_answer = response.json().get("response", "")
            
            # 後處理：確保來源標籤被徹底消除
            remove_tags = [
                "(Cbeta語意搜尋機器人)", "（Cbeta語意搜尋機器人）",
                "(Cbeta-API書目檢索)", "（Cbeta-API書目檢索）",
                "(CBETA全文檢索)", "（CBETA全文檢索）"
            ]
            for tag in remove_tags:
                qwen_answer = qwen_answer.replace(tag, "")
            
            # 後處理：強制加上固定的資料來源結尾
            qwen_answer = qwen_answer.strip()
            if "以上資料來源：CBETA 電子佛典集成" not in qwen_answer:
                qwen_answer += "\n\n以上資料來源：CBETA 電子佛典集成。"
                
            return {"answer": qwen_answer}
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"總合失敗: {str(e)}")

# ================= 3. CBETA全文檢索 (由 API 書目驅動的 Excel 導讀搜尋) =================
@app.post("/api/local_chat")
async def api_local_chat(req: LocalChatRequest):
    """利用官方 API 找到前 3 名書目，再去本地 Excel 資料庫抓取導讀與心得"""
    try:
        # 1. 先去官方書目搜尋前三名
        top_3 = await cbeta_client.search_top_3(req.query)
        if not top_3:
            return {
                "status": "success", 
                "total_found": 0,
                "ai_message": "官方書目無法找到與此關鍵字相關的經文，因此無法進一步於本地全文中檢索。", 
                "results": []
            }
            
        # 2. 提取出前三名的 ID (例如 T0251)
        work_ids = [item.get("work") for item in top_3 if item.get("work")]
        
        # 3. 傳遞給地端資料庫，進行精準過濾
        history_dicts = [{"role": msg.role, "content": msg.content} for msg in req.history]
        result = perform_local_chat(req.query, history_dicts, target_ids=work_ids)
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ================= 3. 發音微服務與校正字典 =================
@app.post("/api/tts")
async def generate_tts(req: TTSRequest):
    """將任意文字 (例如 Qwen 的講稿) 轉為完美校正的語音"""
    filename = f"audio_{uuid.uuid4().hex}.mp3"
    filepath = os.path.join("static", filename)
    success = await tts_svc.generate_audio_file(req.text, filepath, voice=req.voice, rate=req.rate)
    if success:
        return {"status": "success", "audio_url": f"/static/{filename}"}
    raise HTTPException(status_code=500, detail="語音生成失敗")

@app.get("/api/dictionary")
async def get_dict():
    """取得發音校正表"""
    return dict_mgr.get_all()

@app.post("/api/dictionary")
async def add_dict(entry: DictEntry):
    """新增或更新發音校正詞彙"""
    if dict_mgr.add_or_update(entry.original, entry.phonetic):
        return {"status": "success"}
    raise HTTPException(status_code=500)

@app.delete("/api/dictionary/{original}")
async def remove_dict(original: str):
    """刪除發音校正詞彙"""
    if dict_mgr.remove(original):
        return {"status": "success"}
    raise HTTPException(status_code=500)

# ================= 4. 快取機制 (Query Cache) =================
if not os.path.exists(CACHE_DIR):
    os.makedirs(CACHE_DIR)

@app.get("/api/cache_list")
async def list_cache():
    """取得所有歷史查詢快取清單"""
    cache_files = []
    if os.path.exists(CACHE_DIR):
        for f in os.listdir(CACHE_DIR):
            if f.endswith(".json"):
                path = os.path.join(CACHE_DIR, f)
                mtime = os.path.getmtime(path)
                query = f[:-5] # remove .json
                cache_files.append({"query": query, "mtime": mtime})
    
    # Sort by mtime descending (newest first)
    cache_files.sort(key=lambda x: x["mtime"], reverse=True)
    return [item["query"] for item in cache_files]

@app.get("/api/cache/{query}")
async def get_cache(query: str):
    """取得特定關鍵字的快取"""
    file_path = os.path.join(CACHE_DIR, f"{query}.json")
    if os.path.exists(file_path):
        with open(file_path, "r", encoding="utf-8") as f:
            return json.load(f)
    raise HTTPException(status_code=404, detail="Cache not found")

@app.post("/api/cache")
async def save_cache(data: CacheData):
    """儲存特定關鍵字的快取與純文字檔"""
    try:
        json_path = os.path.join(CACHE_DIR, f"{data.query}.json")
        with open(json_path, "w", encoding="utf-8") as f:
            # Handle both pydantic v1 and v2 methods
            data_dict = data.model_dump() if hasattr(data, "model_dump") else data.dict()
            json.dump(data_dict, f, ensure_ascii=False, indent=2)
            
        txt_path = os.path.join(CACHE_DIR, f"{data.query}.txt")
        with open(txt_path, "w", encoding="utf-8") as f:
            f.write(data.synthesis_result)
            
        return {"status": "success"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8001)
