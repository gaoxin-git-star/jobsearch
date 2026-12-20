let all=[], edition=['2026','2025','all'].includes(params.get('year'))?params.get('year'):'2026';
const sort=$('#sort');
const rank = row => edition==='2025'?row.rank_2025:row.rank;
const byRank=(a,b)=>(rank(a)||501)-(rank(b)||501)||(a.rank_2025||501)-(b.rank_2025||501);
function distribution(row,key,label,data){
  if(!data.length) return '';
  return `<div class="distribution"><h3>${label}</h3>${data.map(d=>`<a href="${jobsLink(row.company,{[key]:d.name})}"><span>${safe(d.name)}</span><b>${num(d.count)}</b><i style="width:${Math.min(100,Math.max(1,100*d.count/row.active_count))}%"></i></a>`).join('')}</div>`;
}
function companyCard(row){
  const n=row.active_count, name=safe(row.company);
  const historical=n>0&&['failed','pending'].includes(row.status);
  const locations=row.top_cities.slice(0,3).map(c=>safe(c.name)).join('、');
  const place=locations+(row.city_count>3?' 等'+row.city_count+'地':'');
  const full=row.full_name!==row.company?safe(row.full_name):'';
  const profile=`<div class="profile"><span>${safe(row.reason || '尚无核实记录')}</span><small>核实时间 ${stamp(row.checked_at)}${historical?' · 仅保留上次结果 '+stamp(row.last_seen_at):''}</small></div>`;
  return `<details class="company-row">
    <summary class="gridline">
      <span class="rank">${rank(row)||'—'}</span>
      <div class="company-title"><b>${name}</b>${full?'<small>'+full+'</small>':''}</div>
      <strong class="amount">${n?num(n):row.status==='empty'?'0':'—'}${historical?'<small>历史</small>':''}</strong>
      <span class="location">${place||(n?'地点待确认':'—')}</span>
      ${badge(row.status)}<span class="chevron"></span>
    </summary>
    <div class="expansion">
      ${n?`<div class="distributions">
        ${distribution(row,'city','招聘地点 · '+row.city_count+' 地',row.top_cities)}
        ${distribution(row,'category','主要岗位类别',row.top_categories)}
        <div class="recent"><h3>岗位示例</h3>${row.recent.map(j=>`<a href="${jobsLink(row.company,{q:j.title})}">${safe(j.title)} <span>↗</span></a>`).join('')}</div>
      </div>`:`<b>${row.status==='empty'?'已查询的公开接口没有返回在招岗位':'暂时无法确认该企业的在招数量'}</b>`}
      ${profile}
      <div class="action-row">
        ${n?`<a class="primary" href="${jobsLink(row.company)}">查看 ${num(n)} 个职位 →</a>`:''}
        ${site(row.careers_url||row.source_url,row.careers_url?'招聘官网':'企业官网')}
        <a href="sync-logs.html?company=${encodeURIComponent(row.company)}">核实日志</a>
      </div>
    </div>
  </details>`;
}
function render(){
  const keyword=search.value.trim().toLowerCase();
  const rows=all.filter(row=>edition==='all'||rank(row));
  const live=rows.filter(row=>row.active_count);
  const count=key=>rows.filter(row=>row.status===key).length;
  metrics([
    ['收录企业',rows.length,edition==='all'?'两期榜单及其他企业':'《财富》中国500强'],
    ['有岗位的企业',live.length,'其中 '+count('partial')+' 家部分采集'],
    ['在招岗位',countJobs(rows),'已按职位去重'],
    ['核实失败',count('failed'),count('empty')+' 家接口返回零条']
  ]);
  document.querySelectorAll('[data-year]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.year===edition)));
  statuses(rows,filter.value);
  const visible=rows.filter(r=>matches(r,filter.value)&&
    (!keyword||String(rank(r))===keyword||[r.company,r.full_name,r.alias].some(s=>s&&s.toLowerCase().includes(keyword))));
  const order={jobs:'active_count',city:'city_count',new:'new_count'}[sort.value];
  visible.sort((a,b)=>(order?(b[order]||0)-(a[order]||0):0)||byRank(a,b));
  const sources={'2026':'2026-07/21/content_475181.htm','2025':'2025-07/22/content_467056.htm'};
  $('#source').innerHTML=edition==='all'?'按企业合并两期榜单，另含字节跳动和滴滴':site('https://www.fortunechina.com/fortune500/c/'+sources[edition],'查看原榜单');
  paginate(visible,companyCard,render);
  const state=new URLSearchParams({year:edition});
  if(keyword) state.set('q',search.value);
  if(filter.value) state.set('status',filter.value);
  if(page>1) state.set('page',page);
  state.set('sort',sort.value);
  history.replaceState(null,'','?'+state);
}
function resetPage(){page=1;render();}
$('#editions').onclick=e=>{if(e.target.dataset.year){edition=e.target.dataset.year;resetPage();}};
search.oninput=filter.onchange=sort.onchange=resetPage;
getData('/api/companies').then(items=>{
  all=items;
  sort.value=['rank','jobs','city','new'].includes(params.get('sort'))?params.get('sort'):'jobs';
  statuses(all,params.get('status'));
  render();
}).catch(failed);
