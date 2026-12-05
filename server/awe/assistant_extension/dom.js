/* Static, allowlisted DOM operations. No eval, injected remote code or CAPTCHA actions. */
globalThis.aweDOM=function(operation,data){
  if(!['zujuan.xkw.com','sso.xkw.com','sso.zxxk.com'].includes(location.hostname)||location.protocol!=='https:')throw new Error('scope');
  const visible=node=>!!node&&!!node.getClientRects().length&&getComputedStyle(node).visibility!=='hidden';
  const challenge=()=>/请完成安全验证|拖动滑块|访问过于频繁|请进行验证|请完成验证|人机验证|安全校验未完成|点击完成验证/.test(document.body?.innerText||'')||
    [...document.querySelectorAll('iframe[title*="验证"],iframe[src*="/captcha"],iframe[src*="geetest"],.geetest_panel,.geetest_wind,.yidun_panel,.yidun_popup')].some(visible);
  if(['click','fill','press','main','image_sources'].includes(operation)&&challenge())return {challenge:true};
  let doc=document;
  if(data.frame){
    const frame=[...document.querySelectorAll('iframe')].find(node=>node.src===data.frame);
    try{doc=frame?.contentDocument}catch{}
    if(!doc)return {missing:true};
  }
  const text=node=>(node.innerText??node.textContent??'').trim();
  function css(root,selector){
    if(selector==='..')return root.parentElement?[root.parentElement]:[];
    return [...new Set(selector.split(',').flatMap(part=>{
      const mustVisible=part.includes(':visible');part=part.replaceAll(':visible','');
      return [...root.querySelectorAll(part)].filter(node=>!mustVisible||visible(node));
    }))];
  }
  function query(steps,root=doc){
    let nodes=[root];
    for(const step of steps||[]){
      if(step.kind==='css')nodes=[...new Set(nodes.flatMap(node=>css(node,step.value)))];
      else if(step.kind==='text'){
        const matches=node=>step.exact?text(node)===step.value:text(node).includes(step.value);
        nodes=[...new Set(nodes.flatMap(node=>[...node.querySelectorAll('*')].filter(child=>matches(child)&&![...child.children].some(matches))))];
      }else if(step.kind==='role'){
        const selectors={button:'button,[role="button"],input[type="button"],input[type="submit"]',link:'a,[role="link"]',dialog:'dialog,[role="dialog"],.layui-layer'};
        nodes=[...new Set(nodes.flatMap(node=>css(node,selectors[step.role]||'[role="'+step.role+'"]')))];
        if(step.name)nodes=nodes.filter(node=>{const name=node.getAttribute('aria-label')||text(node)||node.value||'';return step.exact?name===step.name:name.includes(step.name)});
      }else if(step.kind==='nth')nodes=nodes[step.value]?[nodes[step.value]]:[];
      else if(step.kind==='filter')nodes=nodes.filter(node=>(!step.text||text(node).includes(step.text))&&(!step.has||query(step.has,node).length));
      else throw new Error('selector');
    }
    return nodes;
  }
  if(operation==='frames')return [...document.querySelectorAll('iframe')].map(node=>node.src).filter(url=>{try{return new URL(url).origin===location.origin}catch{return false}});
  if(operation==='content')return doc.documentElement.outerHTML;
  if(operation==='image_sources')return [...new Set([...doc.querySelectorAll('.exam-item__cnt img,.tk-quest-item .answer img,.answer-box .exam-item__opt img')].flatMap(node=>[node.currentSrc,node.getAttribute('data-src'),node.getAttribute('data-original'),node.getAttribute('src')].filter(Boolean).map(src=>new URL(src,location.href).href)))];
  if(operation==='main'){
    const paper=window.ZujuanCom?.Paper;
    if(data.name==='paper_ids')return paper?.GetQuesIDList?.()||null;
    if(data.name==='paper_ready')return !!paper?.GetQuesIDList;
    if(data.name==='answers_shown')return !!doc.querySelector('#showAllInfo')?.checked;
    if(data.name==='subject')return (doc.querySelector('.subject-menu__title')?.textContent||'').replace(/\s+/g,'').includes(data.argument);
    if(data.name==='basket_ready'){const node=doc.querySelector('#quesselect'+data.argument);return !!node&&((node.dataset.action==='addToExam'&&node.classList.contains('addques'))||(node.dataset.action==='removeFromBag'&&node.classList.contains('delques')))}
    if(data.name==='basket_added'){const node=doc.querySelector('#quesselect'+data.argument);return node?.dataset.action==='removeFromBag'&&node.classList.contains('delques')}
    if(data.name==='basket_selection'){const node=[...doc.querySelectorAll('.mini-ques-checkbox')].find(node=>node.querySelector('input')?.value===data.argument.id);return !!node&&node.classList.contains('checked')===data.argument.wanted}
    throw new Error('main operation');
  }
  const nodes=query(data.steps),node=nodes[0];
  if(operation==='count')return nodes.length;
  if(operation==='texts')return nodes.map(text);
  if(operation==='values')return nodes.map(node=>node.value);
  if(operation==='visible')return visible(node);
  if(operation==='attached')return !!node;
  if(!node)return {missing:true};
  if(operation==='text')return text(node);
  if(operation==='html')return node.innerHTML;
  if(operation==='attr')return node.getAttribute(data.attribute);
  if(operation==='value')return node.isContentEditable?node.textContent:node.value;
  if(operation==='checked')return !!node.checked;
  if(operation==='click'){
    if(!visible(node))return {missing:true};
    node.scrollIntoView({block:'nearest',inline:'nearest'});node.click();return true;
  }
  if(operation==='fill'){
    if(node.isContentEditable){
      node.focus();node.textContent=data.value;
      node.dispatchEvent(new InputEvent('input',{bubbles:true,inputType:'insertText',data:data.value}));
      node.dispatchEvent(new Event('change',{bubbles:true}));return true;
    }
    const proto=node.tagName==='TEXTAREA'?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;
    const setter=Object.getOwnPropertyDescriptor(proto,'value')?.set;if(!setter)throw new Error('input');
    node.focus();setter.call(node,data.value);node.dispatchEvent(new Event('input',{bubbles:true}));node.dispatchEvent(new Event('change',{bubbles:true}));return true;
  }
  if(operation==='press'&&data.key==='Tab'){
    node.blur();const focusable=[...doc.querySelectorAll('a[href],button,input,select,textarea,[tabindex]')].filter(visible);
    focusable[focusable.indexOf(node)+1]?.focus();return true;
  }
  throw new Error('operation');
};
