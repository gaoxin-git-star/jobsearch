function channelReport(company, expanded) {
  const report = company.report;
  if (!report?.channels?.length) return '';
  const link = 'index.html?company=' + encodeURIComponent(company.company);
  const breakdown = Object.entries(report.counts || {}).map(([key,n]) =>
    key === '校招未细分' ? safe(key) + ' ' + safe(n) : '<a href="' + link + '&amp;q=' + encodeURIComponent(key) + '">' + safe(key) + ' ' + safe(n) + '</a>'
  ).join('　');
  const rows = report.channels.map(c =>
    '<tr>' + [c.name,c.total ?? '—',c.pages,c.fetched,c.duplicates,c.excluded,c.kept]
      .map(cell => '<td>' + safe(cell) + '</td>').join('') + '</tr>'
  ).join('');
  const events = (report.events || []).map(event => safe(event.title)).join('、');
  return '<details' + (expanded ? ' open' : '') + '><summary>' + safe(company.company) +
    ' · 按招聘入口核对</summary><p>' + breakdown + '</p>' +
    '<div class="log-table"><table><thead><tr><th>官网入口</th><th>官网总数</th><th>页数</th>' +
    '<th>读取</th><th>重复</th><th>排除</th><th>入库</th></tr></thead><tbody>' + rows + '</tbody></table></div>' +
    '<p>按招聘需求编号去重，补全 ' + safe(report.enriched) + ' 条岗位详情。' +
    safe(report.intentions) + ' 个校招意向已合并到相应岗位。</p>' +
    (events ? '<p>活动未计入职位　' + events + '</p>' : '') + '</details>';
}

const runs=$('#runs');
let historyRows=[];
function attemptView(a){
  const endpoint=a.endpoint && a.endpoint!==a.url ? site(a.endpoint,'接口') : '';
  const report=a.report?channelReport({company:'华为',report:a.report},false):'';
  return `<div class="attempt">
    <div>${site(a.url,a.channel||'官网')} ${endpoint} ${a.http_status?'HTTP '+safe(a.http_status):''}
    · ${safe(a.pages??'—')} 页 · 读取 ${num(a.read)}${a.total!=null?' / '+num(a.total):''} · 保留 ${num(a.kept)} · ${num(a.duration_ms)} ms</div>
    <small>${safe(a.url)}</small>
    ${a.reason?'<p>'+safe(a.reason)+'</p>':''}${report}
  </div>`;
}
function logCard(row){
  const explanation=row.reason || (row.status==='success'?'已获取公开岗位':'历史记录未提供明细');
  const links=site(row.careers_url||row.source_url,'查看来源');
  return `<details class="log-row">
    <summary><div class="event-line">${badge(row.status)}<b>${safe(row.company)}</b>
      <span>${num(row.job_count)} 个职位 · 新增 ${row.new_count==null?'—':num(row.new_count)}</span>
      <span class="chevron"></span></div>
      <div class="explanation">${safe(explanation)}</div>
    </summary>
    <div class="expansion">
      <div class="detail-line">${stamp(row.checked_at)}　更新 ${num(row.updated_count)}　排除 ${num(row.excluded)}　归档 ${num(row.retired_count)}</div>
      ${row.run?'<small>采集批次 '+safe(row.run)+'</small>':''}
      ${(row.attempts||[]).map(attemptView).join('')}
      ${row.report?channelReport(row,false):''}
      <div class="action-row">${links} ${row.job_count?`<a href="${jobsLink(row.company)}">查看当前职位 →</a>`:''}</div>
    </div>
  </details>`;
}
function render(){
  const log=historyRows[runs.value];
  if(!log) return;
  const rows=log.items;
  const n=key=>rows.filter(r=>r.status===key).length;
  metrics([['核实企业',rows.length,'失败 '+n('failed')+' 家'],['获得岗位',n('success')+n('partial'),'部分采集 '+n('partial')+' 家'],
    ['采集岗位',log.jobs_written??countJobs(rows),'新增 '+num(log.new_count)+' 条'],['接口返回零条',n('empty'),'跳过 '+n('skipped')+' 家']]);
  const q=search.value.trim().toLowerCase();
  statuses(rows,filter.value);
  const visible=rows.filter(r=>matches(r,filter.value)&&(!q||[r.company,r.reason,r.careers_url,r.source_url,JSON.stringify(r.attempts)].join(' ').toLowerCase().includes(q)));
  $('#source').textContent=log.kind==='reconciliation'?'各企业最近一次核实结果':log.duration_ms==null?'历史核实记录':'耗时 '+num(Math.round(log.duration_ms/1000))+' 秒';
  $('#note').textContent=(log.kind==='reconciliation'?'汇总记录合并了多轮核实，新增按升级前的数据库比对。':'')+
    '记录文件 '+(log.verification_id?'verification_'+log.verification_id:'sync_'+log.sync_id)+'.json';
  paginate(visible,logCard,render);
  if(visible.length===1) $('.log-row').open=true;
}
function reset(){page=1;render();}
function normalize(log){
  const rows=log.items||log.company_summary||(log.errors||[]).map(e=>({
    company:e.company||'任务异常', status:'failed', reason:e.error||String(e)
  }));
  return {...log,items:rows.map(r=>({
    ...r,status:r.status||(r.success_count?(r.failure_reasons?.length?'partial':'success'):'failed'),
    reason:r.reason||r.failure_reasons?.join(' · '),job_count:r.job_count??r.success_count??0,
    checked_at:r.checked_at||log.finished_at
  }))};
}
async function load(){
  const [verification,sync]=await Promise.all(['verification','sync'].map(type=>getData('/api/'+type+'/logs?summary=true&limit=50')));
  const ids=new Set(verification.map(r=>r.verification_id));
  historyRows=verification.concat(sync.filter(x=>!x.verification_id||!ids.has(x.verification_id))).map(normalize)
    .sort((a,b)=>String(b.finished_at).localeCompare(String(a.finished_at)));
  if(!historyRows.length){$('#summary').textContent='暂无同步记录';return;}
  runs.innerHTML=historyRows.map((log,i)=>{
    const label=log.kind==='reconciliation'?'全库复核汇总':log.verification_id?'企业核实':'职位同步';
    return `<option value="${i}">${stamp(log.finished_at||log.started_at)}　${label} · ${log.items.length} 家 · ${num(log.jobs_written??countJobs(log.items))} 个岗位</option>`;
  }).join('');
  if(params.get('company')){
    const i=historyRows.findIndex(l=>l.items.some(r=>r.company===params.get('company')));
    if(i>=0)runs.value=i;
  }
  reset();
}
search.oninput=filter.onchange=runs.onchange=reset;
$('#refresh').onclick=()=>load().catch(failed);
$('#reset').onclick=()=>{search.value='';filter.value='';reset();};
load().catch(failed);
