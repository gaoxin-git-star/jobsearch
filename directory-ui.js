const $ = selector => document.querySelector(selector);
const params = new URLSearchParams(location.search);
const safe = x => String(x ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const num = n => Number(n||0).toLocaleString('zh-CN');
const stamp = value => value ? new Date(value).toLocaleString('zh-CN',{hour12:false}) : '未核实';
const labels = {success:'已采集',partial:'部分采集',empty:'接口返回零条',failed:'核实失败',pending:'待核实',skipped:'已跳过',unconfirmed:'未核实岗位'};
const badge = status => `<span class="badge ${Object.hasOwn(labels,status)?status:'pending'}">${safe(labels[status] || status)}</span>`;
const site = (url,title) => /^https?:\/\//i.test(url) ? `<a class="ext" href="${safe(url)}" target="_blank" rel="noopener noreferrer">${safe(title)} ↗</a>` : '';
const jobsLink = (name,filters={}) => 'index.html?'+new URLSearchParams({company:name,...filters})+'#results';
const countJobs = rows => rows.reduce((a,r)=>a+(r.active_count ?? r.job_count ?? 0),0);
const filter = $('#status'), search = $('#search');
search.value = params.get('company') || params.get('q') || '';
async function getData(path){
  const response = await fetch(path);
  if(!response.ok) throw Error('HTTP '+response.status);
  return (await response.json()).items;
}
function failed(error){
  $('#summary').textContent='读取失败，请刷新重试。'+error.message;
}
function metrics(values){
  $('#metrics').innerHTML=values.map(([label,n,hint])=>`<div><span>${safe(label)}</span><strong>${num(n)}</strong><small>${safe(hint)}</small></div>`).join('');
}
function statuses(rows,value){
  const options=[['','全部状态'],['jobs','有岗位'],...Object.entries(labels)];
  filter.innerHTML=options.map(([key,label])=>{
    const n=rows.filter(row=>matches(row,key)).length;
    return n||!key ? `<option value="${key}">${label}（${n}）</option>` : '';
  }).join('');
  if([...filter.options].some(o=>o.value===value)) filter.value=value;
}
function matches(row,key){
  return key==='jobs' ? (row.active_count??row.job_count)>0 : !key || row.status===key;
}
const pageSize=20;
let page=Number(params.get('page'))||1;
function paginate(rows,template,render){
  const pages=Math.ceil(rows.length/pageSize);
  page=Math.min(Math.max(1,pages),Math.max(1,Math.floor(page)));
  const start=(page-1)*pageSize;
  $('#summary').textContent=rows.length ? `共 ${rows.length} 家 · 显示 ${start+1}–${Math.min(rows.length,start+pageSize)}` : '共 0 家';
  $('#records').innerHTML=rows.slice(start,start+pageSize).map(template).join('') ||
    '<p class="empty">没有符合条件的企业，请更换关键词或筛选条件。</p>';
  const buttons=[];
  for(let i=1;i<=pages;i++){
    if(i===1||i===pages||Math.abs(i-page)<=1) buttons.push(`<button data-page="${i}" aria-pressed="${i===page}">${i}</button>`);
    else if(buttons.at(-1)!=='…') buttons.push('…');
  }
  $('#pages').innerHTML=pages<2?'':`<button data-page="${page-1}" ${page===1?'disabled':''}>上一页</button>${buttons.join('')}<button data-page="${page+1}" ${page===pages?'disabled':''}>下一页</button>`;
  $('#pages').onclick=event=>{
    if(!event.target.dataset.page) return;
    page=Number(event.target.dataset.page);
    render();
    $('.browser').scrollIntoView({block:'start'});
  };
}
