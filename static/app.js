let currentAudio = null;
let isLoading = false;
let selectedTextChunk = "";

let localChatHistory = []; 

const input = document.getElementById('queryInput');
const status = document.getElementById('status');
const markTooltipBtn = document.getElementById('markTooltipBtn');

window.onload = function() {
    // Notes logic moved to parent dashboard
};

// ---------------- 標記重點功能 ----------------
document.addEventListener('mouseup', handleSelection);

function handleSelection(e) {
    if (e.target.id === 'queryInput') return;
    
    const selection = window.getSelection();
    const text = selection.toString().trim();

    if (text.length > 0) {
        selectedTextChunk = text;
        markTooltipBtn.style.display = 'block';
        markTooltipBtn.style.left = e.pageX + 'px';
        markTooltipBtn.style.top = (e.pageY - 40) + 'px';
    } else {
        // 不要在這裡隱藏，否則點擊按鈕時會消失
    }
}

document.addEventListener('mousedown', function(e) {
    if (e.target !== markTooltipBtn && window.getSelection().toString().trim() === "") {
        markTooltipBtn.style.display = 'none';
    }
});

markTooltipBtn.addEventListener('click', function() {
    if (selectedTextChunk) {
        // 發送給外層的 Dashboard 處理筆記
        window.parent.postMessage({ type: 'add_note', text: selectedTextChunk }, '*');
    }
    window.getSelection().removeAllRanges();
    markTooltipBtn.style.display = 'none';
});

// ---------------- 語音與 UI 顯示 ----------------
function stopAudio() {
    if (currentAudio) {
        currentAudio.pause();
        currentAudio.src = '';
        currentAudio = null;
    }
}

function playAudio(url, onEnd) {
    stopAudio();
    currentAudio = new Audio(url);
    currentAudio.onended = () => {
        currentAudio = null;
        if (onEnd) onEnd();
    };
    currentAudio.onerror = () => {
        currentAudio = null;
        status.innerText = '❌ 語音發生錯誤';
        isLoading = false;
    };
    currentAudio.play();
}

function playTTS(text, onEnd, onUrlReceived) {
    return fetch('/api/tts', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: text })
    })
    .then(res => res.json())
    .then(data => {
        if (onUrlReceived) onUrlReceived(data.audio_url);
        playAudio(data.audio_url, onEnd);
    });
}

// ---------------- UI 控制 ----------------
function setPanelLoading(prefix, show) {
    const loader = document.getElementById(`loading_${prefix}`);
    const result = document.getElementById(`result_${prefix}`);
    if(show) {
        loader.style.display = 'flex';
        result.style.display = 'none';
        result.innerHTML = '';
    } else {
        loader.style.display = 'none';
        result.style.display = 'block';
    }
}

function updatePanelResult(prefix, htmlContent) {
    setPanelLoading(prefix, false);
    document.getElementById(`result_${prefix}`).innerHTML = htmlContent;
}

// ---------------- 主查詢邏輯 ----------------
window.addEventListener('keydown', function(e) {
    if (e.key === 'Escape') {
        stopAudio();
        isLoading = false;
        status.innerText = '🛑 已停止朗讀/查詢 (Enter 鍵送出 | Esc 鍵停止朗讀)';
    }

    if (e.key === 'Enter' && !isLoading && input.value.trim()) {
        stopAudio(); // 如果有正在播放的語音，強制中斷
        
        const q = input.value.trim();
        const useBot = document.getElementById('cb_bot').checked;
        const useApi = document.getElementById('cb_api').checked;
        const useLocal = document.getElementById('cb_local').checked;

        if(!useBot && !useApi && !useLocal) {
            alert("請至少勾選一個資料來源！");
            return;
        }

        isLoading = true;
        input.value = ""; 
        status.innerText = '⚡ 檢查快取中...';

        fetch('/api/cache/' + encodeURIComponent(q))
            .then(res => {
                if (res.ok) return res.json();
                throw new Error('Not found');
            })
            .then(data => {
                status.innerText = '⚡ 讀取到快取資料！瞬間為您呈現！';
                updatePanelResult('bot', data.bot_result);
                updatePanelResult('api', data.api_result);
                updatePanelResult('local', data.local_result);
                
                const htmlResult = typeof marked !== 'undefined' ? marked.parse(data.synthesis_result) : data.synthesis_result;
                updatePanelResult('synthesis', htmlResult);
                
                isLoading = false; // 釋放鎖，讓使用者可以隨時開始新的搜尋
                playAudio(data.audio_url, function() {
                    status.innerText = '✨ 快取總合導讀朗讀完畢 (Enter 送出 | Esc 停止朗讀)';
                });
            })
            .catch(err => {
                status.innerText = '🔈 覆誦確認中：正在為您同步檢索...';

                playTTS('正在為您同步檢索：' + q, async function() {
                    status.innerText = '⏳ 正在平行呼叫多個大腦...';
                    
                    let promises = [];
            let results = {
                bot_result: "使用者未啟用此資料庫",
                api_result: "使用者未啟用此資料庫",
                local_result: "使用者未啟用此資料庫"
            };

            // 1. CBETA-bot (雲端 LLM)
            if (useBot) {
                setPanelLoading('bot', true);
                let p = fetch('/api/cbeta_bot', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ query: q })
                })
                .then(r => r.json())
                .then(data => {
                    results.bot_result = data.answer;
                    updatePanelResult('bot', data.answer);
                })
                .catch(err => {
                    results.bot_result = '❌ 發生錯誤: ' + err;
                    updatePanelResult('bot', results.bot_result);
                });
                promises.push(p);
            } else {
                updatePanelResult('bot', '（未啟用）');
            }

            // 2. CBETA-API (書目檢索)
            if (useApi) {
                setPanelLoading('api', true);
                let p = fetch('/api/cbeta_api', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ query: q })
                })
                .then(r => r.json())
                .then(data => {
                    results.api_result = data.answer;
                    updatePanelResult('api', data.answer);
                })
                .catch(err => {
                    results.api_result = '❌ 發生錯誤: ' + err;
                    updatePanelResult('api', results.api_result);
                });
                promises.push(p);
            } else {
                updatePanelResult('api', '（未啟用）');
            }

            // 3. QWEN 地端文檔
            if (useLocal) {
                setPanelLoading('local', true);
                localChatHistory.push({ role: "user", content: q });
                let p = fetch('/api/local_chat', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ query: q, history: localChatHistory })
                })
                .then(r => r.json())
                .then(data => {
                    if (data.status === 'error') {
                        results.local_result = data.ai_message;
                        updatePanelResult('local', '<div style="color:red;">' + data.ai_message + '</div>');
                    } else {
                        localChatHistory.push({ role: "assistant", content: data.ai_message });
                        if(localChatHistory.length > 20) localChatHistory = localChatHistory.slice(localChatHistory.length - 20);
                        
                        results.local_result = data.ai_message;
                        
                        let html = '<p style="color:#ffc107;">' + data.ai_message + '</p>';
                        if(data.results && data.results.length > 0) {
                            html += '<hr style="border-color:#444; margin:10px 0;">';
                            data.results.forEach(item => {
                                html += '<div class="note-item" style="border-color:#007bff; font-size:12px;">';
                                html += '<strong>[' + item.id + '] ' + item.title + '</strong><br>';
                                if(item.ai_note) {
                                    html += '<span style="color:#28a745; display:block; margin:5px 0; font-size:13px;">📖 ' + item.ai_note + '</span>';
                                }
                                html += '<span style="color:#aaa;">來源: ' + item.source + '</span>';
                                html += '</div>';
                            });
                        }
                        updatePanelResult('local', html);
                    }
                })
                .catch(err => {
                    results.local_result = '❌ 發生錯誤: ' + err;
                    updatePanelResult('local', results.local_result);
                });
                promises.push(p);
            } else {
                updatePanelResult('local', '（未啟用）');
            }

            // 等待所有啟用的資料源完成
            await Promise.all(promises);

            // 開始進行總合導讀
            status.innerText = '🧠 資料收集完畢，Qwen 正在撰寫總合導讀...';
            setPanelLoading('synthesis', true);

            fetch('/api/synthesize', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    query: q,
                    bot_result: results.bot_result,
                    api_result: results.api_result,
                    local_result: results.local_result
                })
            })
            .then(async r => {
                const data = await r.json();
                if (!r.ok) {
                    throw new Error(data.detail || '伺服器回傳錯誤');
                }
                return data;
            })
            .then(data => {
                const answerText = data.answer || "（無回傳內容）";
                // 使用 marked.js 將 Markdown 轉換為 HTML
                const htmlResult = typeof marked !== 'undefined' ? marked.parse(answerText) : answerText;
                updatePanelResult('synthesis', htmlResult);
                
                status.innerText = '🔊 正在將總合導讀轉換為語音...';
                
                // 將 Markdown 去除符號後再給 TTS 朗讀，避免朗讀出星號
                const plainText = answerText.replace(/[*#_`]/g, '');
                isLoading = false; // 釋放鎖，讓使用者可以隨時開始新的搜尋
                playTTS(plainText, function() {
                    status.innerText = '✨ 總合導讀朗讀完畢 (Enter 送出 | Esc 停止朗讀)';
                }, function(audioUrl) {
                    // 收到音檔網址後，儲存快取
                    fetch('/api/cache', {
                        method: 'POST',
                        headers: {'Content-Type': 'application/json'},
                        body: JSON.stringify({
                            query: q,
                            bot_result: results.bot_result,
                            api_result: results.api_result,
                            local_result: results.local_result,
                            synthesis_result: answerText,
                            audio_url: audioUrl
                        })
                    }).then(() => loadCacheList());
                });
            })
            .catch(err => {
                updatePanelResult('synthesis', '❌ 總合失敗: ' + err);
                status.innerText = '❌ 總合發生錯誤';
                isLoading = false;
            });
        }).catch(err => {
            status.innerText = '❌ 覆誦發生錯誤';
            isLoading = false;
        });
        
        }); // End of cache check catch block
    }
});

// 歷史快取載入功能
function loadCacheList() {
    fetch('/api/cache_list')
        .then(r => r.json())
        .then(queries => {
            const container = document.getElementById('history-buttons');
            if (!container) return;
            container.innerHTML = '';
            
            // 過濾掉測試用的假資料
            const validQueries = queries.filter(q => q !== 'test_query');
            
            if (validQueries.length === 0) {
                container.innerHTML = '<span style="color: #666; font-size: 0.85rem;">暫無歷史紀錄</span>';
                return;
            }
            validQueries.forEach(q => {
                const btn = document.createElement('button');
                btn.className = 'btn btn-secondary';
                btn.style.cssText = 'padding: 4px 10px; font-size: 0.85rem; border-radius: 20px; white-space: nowrap;';
                btn.innerText = q;
                btn.onclick = () => {
                    document.getElementById('queryInput').value = q;
                    // Trigger enter key down event to start search
                    document.getElementById('queryInput').dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter'}));
                };
                container.appendChild(btn);
            });
        })
        .catch(err => console.error('無法載入快取清單:', err));
}

document.addEventListener('DOMContentLoaded', loadCacheList);
