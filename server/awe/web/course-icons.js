/* Lucide geometry is bundled in icons.svg; no runtime network dependency. */
function icon(name,extraClass=''){
  const ns='http://www.w3.org/2000/svg',node=document.createElementNS(ns,'svg');
  node.setAttribute('class','icon'+(extraClass?' '+extraClass:''));node.setAttribute('viewBox','0 0 24 24');
  node.setAttribute('aria-hidden','true');node.setAttribute('focusable','false');
  node.setAttribute('fill','none');node.setAttribute('stroke','currentColor');node.setAttribute('stroke-width','1.75');
  node.setAttribute('stroke-linecap','round');node.setAttribute('stroke-linejoin','round');
  const use=document.createElementNS(ns,'use');use.setAttribute('href','#i-'+name);node.append(use);return node;
}
function actionIcon(label){
  if(/断开/.test(label))return 'x';
  if(/Chrome|浏览器/.test(label))return 'settings-2';
  if(/关闭/.test(label))return 'x';
  if(/添加资料/.test(label))return 'file-plus-2';
  if(/二维码|扫码/.test(label))return 'qr-code';
  if(/登录/.test(label))return 'log-in';
  if(/重试|重新读取|刷新页面/.test(label))return 'refresh-cw';
  if(/清除|移除/.test(label))return 'trash-2';
  if(/另组一份|重新组卷/.test(label))return 'copy-plus';
  if(/新建组卷/.test(label))return 'file-plus-2';
  if(/返回当前|返回任务列表|回到任务/.test(label))return 'arrow-left';
  if(/查看任务列表/.test(label))return 'history';
  if(/继续设置/.test(label))return 'settings-2';
  if(/重置筛选/.test(label))return 'refresh-cw';
  if(/下一步/.test(label))return 'arrow-right';
  if(/上一步|返回修改/.test(label))return 'arrow-left';
  if(/保存/.test(label))return 'save';
  if(/暂不继续|停止/.test(label))return 'pause';
  if(/继续找题/.test(label))return 'play';
  if(/开始找题|分析课程/.test(label))return 'search';
  if(/按当前比例|调整/.test(label))return 'sliders-horizontal';
  if(/模型/.test(label))return 'settings-2';
  if(/生成|官网导出/.test(label))return 'file-plus-2';
  if(/查看|预览/.test(label))return 'eye';
  return 'check';
}
function setActionText(node,text){node.replaceChildren(icon(actionIcon(text)),document.createTextNode(text))}
function initializePageIcons(){
  for(const node of document.querySelectorAll('button')){
    if(node.dataset.iconOnly)node.replaceChildren(icon(node.dataset.iconOnly));
    else if(!node.querySelector('svg'))setActionText(node,node.textContent);
  }
  document.getElementById('file-preview-download').prepend(icon('download'));
}
initializePageIcons();
