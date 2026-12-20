let jobs = [], totalResults = 0;
let facets = {company:{}, category:{}, city:{}};
const API_BASE = window.location.protocol === 'file:' ? 'http://127.0.0.1:8080' : window.location.origin;
const state = {query:'', company:'', category:'', city:'', experience:'', companySearch:'', citySearch:'', sort:'newest', visible:8, saved:JSON.parse(localStorage.getItem('job-radar-saved') || '[]'), loading:false};
const EXPERIENCE_OPTIONS = ['不限制','应届/实习','1-3年','3-5年','5-10年','10年以上'];
const $ = selector => document.querySelector(selector);
const citiesOf = job => job.cities?.length ? job.cities : [job.city];
const shortCity = job => (state.city || job.city) + (citiesOf(job).length > 1 ? ' 等' + citiesOf(job).length + '地' : '');
const jobDate = job => (job.date_kind ? job.date_kind + ' ' : '') + (job.date || '');
const safe = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const tagsOf = job => Array.isArray(job.tags) ? job.tags : [];
const displayTags = job => job.company === '华为' && job.external_id ? [...tagsOf(job), '岗位编号 ' + job.external_id] : tagsOf(job);
function fillSelect(id, values, placeholder, selected) { const select=$(id); if(!select)return; select.innerHTML=`<option value="">${placeholder}</option>`+values.map(value=>`<option value="${safe(value)}">${safe(value)}</option>`).join(''); select.value=selected||''; }
function matchingOptions(field){ const keyword=String(state[`${field}Search`]||'').trim().toLowerCase(); return Object.keys(facets[field]).filter(value=>!keyword||String(value).toLowerCase().includes(keyword)); }
function refreshFilterOptions(){ fillSelect('#companyFilter',matchingOptions('company'),'全部公司',state.company); fillSelect('#categoryFilter',Object.keys(facets.category),'全部岗位',state.category); fillSelect('#cityFilter',matchingOptions('city'),'全部地点',state.city); fillSelect('#experienceFilter',EXPERIENCE_OPTIONS,'全部经验',state.experience); }
function renderSuggestions(field){const panel=$(`#${field}Suggestions`);if(!panel)return;const keyword=String(state[`${field}Search`]||'').trim();if(!keyword){panel.innerHTML='';panel.classList.remove('visible');return;}const values=matchingOptions(field);panel.innerHTML=values.slice(0,8).map(value=>`<button type="button" role="option" data-suggestion-field="${field}" data-suggestion-value="${safe(value)}"><span>${safe(value)}</span><small>${facets[field][value]} 个职位</small></button>`).join('');if(values.length>8)panel.insertAdjacentHTML('beforeend',`<div class="suggestion-more">共 ${values.length} 项匹配</div>`);panel.classList.toggle('visible',values.length>0);}
function chooseSuggestion(field,value){state[`${field}Search`]=value;state[field]=value;const input=$(`#${field}Search`);if(input)input.value=value;const panel=$(`#${field}Suggestions`);if(panel){panel.classList.remove('visible');panel.innerHTML='';}state.visible=8;refreshFilterOptions();loadFromApi();}
function render(){ const shown=jobs.slice(0,state.visible); $('#totalJobs').textContent=totalResults.toLocaleString(); $('.results h2').textContent=state.company ? state.company+' · 在招职位' : '为你推荐的职位'; $('#companyCount').textContent=Object.keys(facets.company).length; $('#resultSummary').textContent=`共 ${totalResults} 个职位 · 直接来自官方招聘网站`; $('#jobList').innerHTML=shown.length?shown.map(job=>`<article class="job-card" data-detail="${job.id}" tabindex="0" role="button" aria-label="查看 ${safe(job.title)} 详情"><div class="company-logo logo-generic">${safe(String(job.company||'').slice(0,2))}</div><div><h3 class="job-title">${safe(job.title)}</h3><div class="job-meta"><span class="company-name">${safe(job.company)}</span><span>⌖ ${safe(shortCity(job))}</span><span>◷ ${safe(job.experience)}</span><span>${safe(job.category)}</span></div><div class="job-tags">${displayTags(job).map(tag=>`<span class="tag">${safe(tag)}</span>`).join('')}</div></div><div class="job-date">${safe(jobDate(job))}<a class="source-link" href="${safe(job.source)}" target="_blank" rel="noopener" data-source>官网 ↗</a></div><button class="save-btn ${state.saved.includes(job.id)?'saved':''}" data-save="${job.id}" aria-label="收藏职位">${state.saved.includes(job.id)?'♥':'♡'}</button></article>`).join(''):`<div class="empty"><div>⌕</div><strong>没有找到匹配职位</strong><p>试试调整关键词或筛选条件</p></div>`; $('#loadMore').style.display=state.visible<totalResults?'block':'none'; $('#savedCount').textContent=state.saved.length; document.querySelectorAll('#jobList [data-save]').forEach(button=>button.addEventListener('click',event=>{event.stopPropagation();toggleSave(Number(button.dataset.save));})); document.querySelectorAll('#jobList [data-detail]').forEach(card=>{card.addEventListener('click',event=>{if(event.target.closest('[data-save]')||event.target.closest('[data-source]'))return;openJobDetail(Number(card.dataset.detail));});card.addEventListener('keydown',event=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();openJobDetail(Number(card.dataset.detail));}});}); }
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
async function loadFacets(){
  const response = await fetch(API_BASE + '/api/job-filters');
  if (!response.ok) throw new Error('无法获取筛选项');
  facets = await response.json();
  refreshFilterOptions();
  $('#companyCount').textContent = Object.keys(facets.company).length;
  for (const field of ['company','city']) {
    if (document.activeElement === $('#' + field + 'Search')) renderSuggestions(field);
  }
}

async function loadFromApi(refreshCatalog = false, append = false){
  const sequence = ++loadSequence;
  const params = new URLSearchParams({sort:state.sort,limit:'40',offset:append?jobs.length:0});
  if (state.query.trim()) params.set('q', state.query.trim());
  for (const name of ['company','city','category','experience']) {
    if (state[name]) params.set(name, state[name]);
  }
  if (refreshCatalog) {
    refreshStats();
    loadFacets().catch(error=>showToast(error.message));
  }
  state.loading = true;
  $('#loadMore').disabled = true;
  if (!append) state.visible = 8;
  try {
    const response = await fetch(API_BASE + '/api/jobs?' + params);
    if (!response.ok) throw new Error('HTTP ' + response.status);
    const payload = await response.json();
    if (sequence !== loadSequence) return;
    totalResults = payload.total;
    jobs = append ? jobs.concat(payload.items) : payload.items;
    render();
  } catch (error) {
    if (sequence !== loadSequence) return;
    if (!append) {
      jobs = [];
      totalResults = 0;
      render();
      $('#resultSummary').textContent = '加载失败，请检查服务后重试';
    } else state.visible -= 8;
    showToast('职位更新失败，' + error.message);
  } finally {
    if (sequence === loadSequence) {
      state.loading = false;
      $('#loadMore').disabled = false;
    }
  }
}
function applyFilter(name,value){state[name]=value;state.visible=8;loadFromApi();}
['company','category','city','experience'].forEach(name=>$(`#${name}Filter`).addEventListener('change',event=>applyFilter(name,event.target.value)));
['company','city'].forEach(name=>{const input=$(`#${name}Search`);input.addEventListener('input',event=>{state[`${name}Search`]=event.target.value;const selected=state[name];state[name]='';refreshFilterOptions();renderSuggestions(name);if(selected){state.visible=8;loadFromApi();}});input.addEventListener('focus',()=>renderSuggestions(name));});
document.addEventListener('click',event=>{const suggestion=event.target.closest('[data-suggestion-field]');if(suggestion){chooseSuggestion(suggestion.dataset.suggestionField,suggestion.dataset.suggestionValue);return;}if(!event.target.closest('.filter-select-search'))['company','city'].forEach(name=>{const panel=$(`#${name}Suggestions`);if(panel)panel.classList.remove('visible');});});
$('#searchInput').addEventListener('input',event=>{state.query=event.target.value;state.visible=8;clearTimeout(window.__searchTimer);window.__searchTimer=setTimeout(loadFromApi,220);});
$('#sortSelect').addEventListener('change',event=>{state.sort=event.target.value;loadFromApi();}); $('#loadMore').addEventListener('click',()=>{state.visible+=8;if(state.visible>jobs.length && jobs.length<totalResults)loadFromApi(false,true);else render();});
$('#clearFilters').addEventListener('click',()=>{state.query='';state.company='';state.category='';state.city='';state.experience='';state.companySearch='';state.citySearch='';$('#searchInput').value='';$('#companySearch').value='';$('#citySearch').value='';state.visible=8;refreshFilterOptions();loadFromApi();});
$('#detailClose').addEventListener('click',closeJobDetail);$('#jobDetailBackdrop').addEventListener('click',closeJobDetail);document.addEventListener('keydown',event=>{if(event.key==='Escape'&&$('#jobDetailModal').classList.contains('open'))closeJobDetail();});
$('#syncButton').addEventListener('click',async()=>{const button=$('#syncButton');button.disabled=true;button.textContent='同步中…';try{const response=await fetch(`${API_BASE}/api/sync`,{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});if(!response.ok)throw new Error(`HTTP ${response.status}`);const queued=await response.json();if(queued.status==='running')showToast('已有同步任务在运行');let status={status:'running'};while(status.status==='running'){await new Promise(resolve=>setTimeout(resolve,1000));const check=await fetch(`${API_BASE}/api/sync/status`);if(!check.ok)throw new Error(`status HTTP ${check.status}`);status=await check.json();if(status.source_count)button.textContent="同步 "+status.checked+"/"+status.source_count;}if(status.status!=='completed')throw new Error(status.errors?.[0]||'请查看同步日志');await loadFromApi(true);showToast(`同步完成，采集 ${status.collected||0} 个职位`);}catch(error){console.error(error);showToast(`同步失败：${error.message}`);}finally{button.disabled=false;button.textContent='↻ 同步职位';}});
const initialParams = new URLSearchParams(window.location.search);
state.company = initialParams.get('company') || '';
state.city = initialParams.get('city') || '';
state.category = initialParams.get('category') || '';
state.query = initialParams.get('q') || '';
$('#searchInput').value = state.query;
refreshFilterOptions();
$('#resultSummary').textContent = '正在加载职位…';
loadFromApi(true);
