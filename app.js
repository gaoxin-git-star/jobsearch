let jobs = [
  {id:1,company:'字节跳动',title:'高级前端开发工程师',city:'北京',category:'研发',experience:'3-5年',tags:['React','TypeScript'],date:'今天',source:'https://jobs.bytedance.com/zh/position/'},
  {id:2,company:'腾讯',title:'AI 算法工程师（大模型方向）',city:'深圳',category:'研发',experience:'3-5年',tags:['机器学习','NLP'],date:'今天',source:'https://careers.tencent.com/'},
  {id:3,company:'阿里巴巴',title:'产品经理-淘宝用户增长',city:'杭州',category:'产品',experience:'3-5年',tags:['用户增长','电商'],date:'昨天',source:'https://talent.alibaba.com/'},
  {id:4,company:'美团',title:'数据产品经理',city:'北京',category:'产品',experience:'1-3年',tags:['数据产品','SQL'],date:'昨天',source:'https://zhaopin.meituan.com/'}
];
let catalogJobs = [...jobs];
const API_BASE = window.location.port === '8080' ? window.location.origin : 'http://127.0.0.1:8000';
const state = {query:'', company:'', category:'', city:'', experience:'', companySearch:'', citySearch:'', sort:'newest', visible:8, saved:JSON.parse(localStorage.getItem('job-radar-saved') || '[]'), loading:false};
const EXPERIENCE_OPTIONS = ['不限制','应届/实习','1-3年','3-5年','5-10年','10年以上'];
const $ = selector => document.querySelector(selector);
const citiesOf = job => job.cities?.length ? job.cities : [job.city];
const shortCity = job => (state.city || job.city) + (citiesOf(job).length > 1 ? ' 等' + citiesOf(job).length + '地' : '');
const jobDate = job => (job.date_kind ? job.date_kind + ' ' : '') + (job.date || '');
const unique = (list, key) => [...new Set(list.flatMap(item => key === 'city' ? citiesOf(item) : [item[key]]).filter(Boolean))].sort((a,b)=>String(a).localeCompare(String(b),'zh-CN'));
const safe = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const tagsOf = job => Array.isArray(job.tags) ? job.tags : [];
const displayTags = job => job.external_id ? [...tagsOf(job), '岗位编号 ' + job.external_id] : tagsOf(job);
function dateRank(value){const text=String(value||'').trim();const now=new Date();if(text==='今天')return Date.now();if(text==='昨天')return Date.now()-86400000;if(text==='前天')return Date.now()-172800000;const match=text.match(/(20\d{2})[年\-/](\d{1,2})[月\-/](\d{1,2})/);if(match)return new Date(Number(match[1]),Number(match[2])-1,Number(match[3])).getTime();const parsed=Date.parse(text);return Number.isNaN(parsed)?0:parsed;}
function fillSelect(id, values, placeholder, selected) { const select=$(id); if(!select)return; select.innerHTML=`<option value="">${placeholder}</option>`+values.map(value=>`<option value="${safe(value)}">${safe(value)}</option>`).join(''); select.value=selected||''; }
function matchingOptions(field){ const keyword=String(state[`${field}Search`]||'').trim().toLowerCase(); return unique(catalogJobs,field).filter(value=>!keyword||String(value).toLowerCase().includes(keyword)); }
function refreshFilterOptions(){ fillSelect('#companyFilter',matchingOptions('company'),'全部公司',state.company); fillSelect('#categoryFilter',unique(catalogJobs,'category'),'全部岗位',state.category); fillSelect('#cityFilter',matchingOptions('city'),'全部地点',state.city); fillSelect('#experienceFilter',EXPERIENCE_OPTIONS,'全部经验',state.experience); }
function locallyFiltered(){ const q=state.query.trim().toLowerCase(); const list=jobs.filter(job=>{const text=`${job.title} ${job.company} ${job.city} ${job.category} ${tagsOf(job).join(' ')}`.toLowerCase();return(!q||text.includes(q))&&(!state.company||job.company===state.company)&&(!state.category||job.category===state.category)&&(!state.city||citiesOf(job).includes(state.city))&&(!state.experience||job.experience===state.experience);}); if(state.sort==='company')list.sort((a,b)=>String(a.company).localeCompare(String(b.company),'zh-CN')); if(state.sort==='title')list.sort((a,b)=>String(a.title).localeCompare(String(b.title),'zh-CN')); if(state.sort==='oldest')list.sort((a,b)=>dateRank(a.date)-dateRank(b.date)); else if(state.sort==='newest')list.sort((a,b)=>dateRank(b.date)-dateRank(a.date)); return list; }
function renderSuggestions(field){const panel=$(`#${field}Suggestions`);if(!panel)return;const keyword=String(state[`${field}Search`]||'').trim();if(!keyword){panel.innerHTML='';panel.classList.remove('visible');return;}const values=matchingOptions(field);panel.innerHTML=values.slice(0,8).map(value=>`<button type="button" role="option" data-suggestion-field="${field}" data-suggestion-value="${safe(value)}"><span>${safe(value)}</span><small>${catalogJobs.filter(job=>field==='city'?citiesOf(job).includes(value):job[field]===value).length} 个职位</small></button>`).join('');if(values.length>8)panel.insertAdjacentHTML('beforeend',`<div class="suggestion-more">共 ${values.length} 项匹配</div>`);panel.classList.toggle('visible',values.length>0);}
function chooseSuggestion(field,value){state[`${field}Search`]=value;state[field]=value;const input=$(`#${field}Search`);if(input)input.value=value;const panel=$(`#${field}Suggestions`);if(panel){panel.classList.remove('visible');panel.innerHTML='';}state.visible=8;refreshFilterOptions();loadFromApi();}
function render(){ const list=locallyFiltered(),shown=list.slice(0,state.visible); $('#totalJobs').textContent=list.length; $('#companyCount').textContent=unique(catalogJobs,'company').length; $('#resultSummary').textContent=`共 ${list.length} 个职位 · 直接来自官方招聘网站`; $('#jobList').innerHTML=shown.length?shown.map(job=>`<article class="job-card" data-detail="${job.id}" tabindex="0" role="button" aria-label="查看 ${safe(job.title)} 详情"><div class="company-logo logo-generic">${safe(String(job.company||'').slice(0,2))}</div><div><h3 class="job-title">${safe(job.title)}</h3><div class="job-meta"><span class="company-name">${safe(job.company)}</span><span>⌖ ${safe(shortCity(job))}</span><span>◷ ${safe(job.experience)}</span><span>${safe(job.category)}</span></div><div class="job-tags">${displayTags(job).map(tag=>`<span class="tag">${safe(tag)}</span>`).join('')}</div></div><div class="job-date">${safe(jobDate(job))}<a class="source-link" href="${safe(job.source)}" target="_blank" rel="noopener" data-source>官网 ↗</a></div><button class="save-btn ${state.saved.includes(job.id)?'saved':''}" data-save="${job.id}" aria-label="收藏职位">${state.saved.includes(job.id)?'♥':'♡'}</button></article>`).join(''):`<div class="empty"><div>⌕</div><strong>没有找到匹配职位</strong><p>试试调整关键词或筛选条件</p></div>`; $('#loadMore').style.display=state.visible<list.length?'block':'none'; $('#savedCount').textContent=state.saved.length; document.querySelectorAll('#jobList [data-save]').forEach(button=>button.addEventListener('click',event=>{event.stopPropagation();toggleSave(Number(button.dataset.save));})); document.querySelectorAll('#jobList [data-detail]').forEach(card=>{card.addEventListener('click',event=>{if(event.target.closest('[data-save]')||event.target.closest('[data-source]'))return;openJobDetail(Number(card.dataset.detail));});card.addEventListener('keydown',event=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();openJobDetail(Number(card.dataset.detail));}});}); }
function detailValue(value,fallback='官方未提供'){return value&&String(value).trim()?value:fallback;}
function openJobDetail(id){const job=jobs.find(item=>Number(item.id)===Number(id));if(!job)return;const modal=$('#jobDetailModal');$('#detailCompany').textContent=job.company||'官方招聘';$('#detailTitle').textContent=job.title||'职位详情';$('#detailMeta').innerHTML=`<span>⌖ ${safe(citiesOf(job).join('、')||'待确认')}</span><span>◷ ${safe(job.experience||'不限制')}</span><span>${safe(job.category||'其他')}</span><span>${safe(jobDate(job))}</span>`;$('#detailTags').innerHTML=displayTags(job).map(tag=>`<span class="tag">${safe(tag)}</span>`).join('');$('#detailResponsibilities').textContent=detailValue(job.responsibilities,job.description||'官方未提供');$('#detailRequirements').textContent=detailValue(job.requirements);$('#detailBenefits').textContent=detailValue(job.benefits);$('#detailSource').href=job.source||'#';$('#detailSource').textContent=job.source?'打开官网职位页面 ↗':'暂无官方链接';$('#detailSource').style.display=job.source?'inline-flex':'none';$('#detailEmptySource').style.display=job.source?'none':'block';modal.classList.add('open');modal.setAttribute('aria-hidden','false');document.body.classList.add('modal-open');$('#detailClose').focus();}
function closeJobDetail(){const modal=$('#jobDetailModal');modal.classList.remove('open');modal.setAttribute('aria-hidden','true');document.body.classList.remove('modal-open');}
function showToast(message){const toast=$('#toast');toast.textContent=message;toast.classList.add('show');setTimeout(()=>toast.classList.remove('show'),1800);}
function toggleSave(id){state.saved=state.saved.includes(id)?state.saved.filter(item=>item!==id):[...state.saved,id];localStorage.setItem('job-radar-saved',JSON.stringify(state.saved));render();showToast(state.saved.includes(id)?'已收藏职位':'已取消收藏');}
async function refreshStats(){
  try {
    const result = await fetch(API_BASE + '/api/health');
    if (!result.ok) return;
    const stats = await result.json();
    const pct = stats.active_jobs ? Math.round(stats.recent * 100 / stats.active_jobs) : 0;
    $('#todayCount').textContent = stats.new_today;
    $('#freshness').textContent = pct + '%';
    $('.freshness-bar i').style.width = pct + '%';
    $('#lastSync').textContent = stats.last_seen_at ? '最近同步 ' + new Date(stats.last_seen_at).toLocaleString('zh-CN', {month:'numeric', day:'numeric', hour:'2-digit', minute:'2-digit'}) : '暂无同步记录';
  } catch (error) { console.warn('无法读取同步统计', error); }
}
let loadSequence = 0;
let catalogReady = false;
async function loadFromApi(refreshCatalog = false){
  const sequence = ++loadSequence;
  const params = new URLSearchParams();
  const full = refreshCatalog || !catalogReady;
  if (!full) {
    if (state.query.trim()) params.set('q', state.query.trim());
    for (const name of ['company','city','category','experience']) {
      if (state[name]) params.set(name, state[name]);
    }
  }
  const isCatalog = !params.toString();
  if (isCatalog) refreshStats();
  params.set('limit','10000');
  state.loading = true;
  try {
    const items = [];
    let total;
    do {
      params.set('offset', String(items.length));
      const response = await fetch(API_BASE + '/api/jobs?' + params);
      if (!response.ok) throw new Error('HTTP ' + response.status);
      const payload = await response.json();
      if (sequence !== loadSequence) return;
      if (!Array.isArray(payload.items)) throw new Error('职位数据格式错误');
      total = payload.total;
      if (!payload.items.length && items.length < total) throw new Error('职位分页数据不完整');
      items.push(...payload.items);
    } while (items.length < total);
    jobs = items;
    if (isCatalog) {
      catalogJobs = items;
      catalogReady = true;
    }
    refreshFilterOptions();
    render();
    for (const field of ['company','city']) {
      if (document.activeElement === $('#' + field + 'Search')) renderSuggestions(field);
    }
  } catch (error) {
    if (sequence !== loadSequence) return;
    console.warn('职位更新失败', error);
    jobs = catalogJobs;
    render();
    showToast('职位更新失败，正在显示本地数据');
  } finally {
    if (sequence === loadSequence) state.loading = false;
  }
}
function applyFilter(name,value){state[name]=value;state.visible=8;loadFromApi();}
['company','category','city','experience'].forEach(name=>$(`#${name}Filter`).addEventListener('change',event=>applyFilter(name,event.target.value)));
['company','city'].forEach(name=>{const input=$(`#${name}Search`);input.addEventListener('input',event=>{state[`${name}Search`]=event.target.value;const selected=state[name];state[name]='';refreshFilterOptions();renderSuggestions(name);if(selected){state.visible=8;loadFromApi();}});input.addEventListener('focus',()=>renderSuggestions(name));});
document.addEventListener('click',event=>{const suggestion=event.target.closest('[data-suggestion-field]');if(suggestion){chooseSuggestion(suggestion.dataset.suggestionField,suggestion.dataset.suggestionValue);return;}if(!event.target.closest('.filter-select-search'))['company','city'].forEach(name=>{const panel=$(`#${name}Suggestions`);if(panel)panel.classList.remove('visible');});});
$('#searchInput').addEventListener('input',event=>{state.query=event.target.value;state.visible=8;clearTimeout(window.__searchTimer);window.__searchTimer=setTimeout(loadFromApi,220);});
$('#sortSelect').addEventListener('change',event=>{state.sort=event.target.value;render();}); $('#loadMore').addEventListener('click',()=>{state.visible+=8;render();});
$('#clearFilters').addEventListener('click',()=>{state.query='';state.company='';state.category='';state.city='';state.experience='';state.companySearch='';state.citySearch='';$('#searchInput').value='';$('#companySearch').value='';$('#citySearch').value='';state.visible=8;refreshFilterOptions();loadFromApi();});
$('#detailClose').addEventListener('click',closeJobDetail);$('#jobDetailBackdrop').addEventListener('click',closeJobDetail);document.addEventListener('keydown',event=>{if(event.key==='Escape'&&$('#jobDetailModal').classList.contains('open'))closeJobDetail();});
$('#syncButton').addEventListener('click',async()=>{const button=$('#syncButton');button.disabled=true;button.textContent='同步中…';try{const response=await fetch(`${API_BASE}/api/sync`,{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});if(!response.ok)throw new Error(`HTTP ${response.status}`);const queued=await response.json();if(queued.status==='running'){showToast('已有同步任务在运行');return;}let status={status:'running'};for(let index=0;index<360&&status.status==='running';index++){await new Promise(resolve=>setTimeout(resolve,1000));const check=await fetch(`${API_BASE}/api/sync/status`);if(!check.ok)throw new Error(`status HTTP ${check.status}`);status=await check.json();}if(status.status!=='completed')throw new Error('同步仍在后台运行，请稍后查看同步日志');await loadFromApi(true);showToast(`同步完成，采集 ${status.collected||0} 个职位`);}catch(error){console.error(error);showToast(`同步失败：${error.message}`);}finally{button.disabled=false;button.textContent='↻ 同步职位';}});
const initialParams = new URLSearchParams(window.location.search);
state.company = initialParams.get('company') || '';
state.query = initialParams.get('q') || '';
$('#searchInput').value = state.query;
refreshFilterOptions();
$('#resultSummary').textContent = '正在加载职位…';
loadFromApi(true);
