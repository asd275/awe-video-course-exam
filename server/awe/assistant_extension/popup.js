chrome.runtime.sendMessage({type:'status'},value=>{document.getElementById('state').textContent=value?.connected?'已配对本地组卷服务。若本地服务已停止，请先启动服务。':'尚未连接。请在本地组卷网页打开“正常Chrome连接”，点击“连接组卷助手”。'});
document.getElementById('disconnect').onclick=()=>chrome.runtime.sendMessage({type:'disconnect'},()=>window.close());
