import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {intentFor, restoreIntent, resolveJob, verifiedBlob} from './recovery.ts'
import {api, identify, transfer, sha256, cut, acceptArtifact, validateProject, newer, checkMedia} from './e01.ts'

test('损坏的缓存不恢复任务，也不阻塞用户手动导出',()=>{
  for(const raw of ['{','null','[]',JSON.stringify({...intentFor('r2'),jobId:'   '})]){
    assert.equal(restoreIntent(raw,'r2'),null)
  }
})
test('编辑拒绝保留 409、冲突类型和服务端当前版本',async t=>{
  for(const conflict of [{code:'KEY_CONFLICT'},{code:'REVISION_CONFLICT',currentRevision:'r2'}]){
    const mock=t.mock.method(globalThis,'fetch',async()=>Response.json(conflict,{status:409}))
    await assert.rejects(api.edit({groupId:'independent'}),{
      status:409,message:conflict.code,code:conflict.code,currentRevision:conflict.currentRevision
    })
    mock.mock.restore()
  }
})

const file = new File(['abcdef'], 'renamed.mov')
const digest = await sha256(file)
const sources = {a:{digestRef:digest, ref:'a.mov',text:'示例'}}
test('只按本地合成清单的唯一摘要识别，拒绝同名异体与歧义',async()=>{
  assert.equal(await identify(file,sources),'a')
  await assert.rejects(identify(new File(['xyz'],'a.mov'),sources))
  await assert.rejects(identify(file,{...sources,b:sources.a}))
})
test('断点恢复仅补缺块，提交完整有序的摘要清单',async()=>{
  const sent=[]
  const existing={n:1,sha256:await sha256(file.slice(0,3)),bytes:3}
  const manifest=await transfer(file,3,[existing],async(n,data,hash)=>{
    sent.push(n)
    return {n,bytes:data.size,sha256:hash}
  })
  assert.deepEqual(sent,[2])
  assert.deepEqual(manifest,[{n:1,sha256:existing.sha256},{n:2,sha256:await sha256(file.slice(3))}])
  await assert.rejects(transfer(file,3,[{...existing,sha256:'bad'}],()=>assert.fail()))
  await assert.rejects(transfer(file,0,[],()=>assert.fail()))
  await assert.rejects(transfer(file,3,[],async()=>existing))
})
test('首秒波纹删除并拒绝旧回执',()=>{
  const project={projectId:'synthetic-E01',revision:'r1',clips:[...'ajgdhi'].map((id,i)=>({
    id,assetId:id,startUs:i*2000000,inUs:0,outUs:2000000
  }))}
  const cmd=cut(project)
  assert.deepEqual(cmd.commands,[{op:'rippleDelete',clipId:'a',fromSourceUs:0,toSourceUs:1000000}])
  assert.equal(cmd.baseRevision,'r1')
  const next={...project,revision:'r2',clips:project.clips.map((c,i)=>({...c,
    startUs:i?c.startUs-1000000:0,inUs:i?0:1000000}))}
  validateProject(next)
  assert.throws(()=>validateProject({...project,revision:'r2'}))
  assert.throws(()=>cut(next))
  assert.equal(acceptArtifact('r2','r1','r1'),false)
  assert.equal(acceptArtifact('r2','r2','r1'),false)
  assert.equal(acceptArtifact('r2','r2','r2'),true)
})

test('仅当前版本、当前任务的新序号能更新播放器',()=>{
  const cursor={revision:'r2',jobId:'job2',seq:2}
  const events=[['r1','job1',20],['r2','job1',19],['r2','job2',3],['r2','job2',2],['r1','job1',21]]
  const accepted=[]
  events.forEach(([revision,jobId,seq],i)=>{
    if(newer(cursor,{revision,jobId,seq})){
      cursor.seq=seq
      accepted.push(i)
    }
  })
  assert.deepEqual(accepted,[2])
})

test('服务端文件的版本、摘要和 Range 必须匹配当前任务',async()=>{
  const response=(revision,etag,status=206)=>new Response('x',{status,headers:{
    'X-Revision':revision,ETag:etag,'Content-Range':'bytes 0-0/100'
  }})
  const tag='"'+digest+'"'
  await checkMedia(response('r2',tag),'r2',digest)
  await assert.rejects(checkMedia(response('r1',tag),'r2',digest))
  await assert.rejects(checkMedia(response('r2','bad'),'r2',digest))
  await assert.rejects(checkMedia(response('r2',tag,200),'r2',digest))
})

if(process.env.FP_E01_CONTRACT){
  test('跨分支 E01 工程、编辑请求、事件下标和结果显示策略',()=>{
    const c=JSON.parse(readFileSync(process.env.FP_E01_CONTRACT,'utf8'))
    assert.deepEqual(cut(c.project),c.edit)
    validateProject(c.editedProject)
    const cursor={...c.view}
    const accepted=[]
    c.events.forEach((event,index)=>{
      if(newer(cursor,event)){
        cursor.seq=event.seq
        accepted.push(index)
      }
    })
    assert.deepEqual(accepted,c.accepted)
    for(const row of c.artifacts)
      assert.equal(acceptArtifact(cursor.revision,row.requested,row.actual),row.display)
  })
}

test('刷新时按原键同体续查，已知任务号不再提交，无意图不 POST',async()=>{
  const intent=intentFor('r2')
  const sent=[]
  const submit=async request=>{sent.push(request);return {jobId:'job2'}}
  assert.equal(restoreIntent(null,'r2'),null)
  assert.equal(restoreIntent(JSON.stringify(intent),'r1'),null)
  assert.equal(restoreIntent(JSON.stringify({...intent,key:'changed'}),'r2'),null)
  assert.equal(restoreIntent(JSON.stringify({...intent,body:{...intent.body,baseRevision:'r1'}}),'r2'),null)
  const job=await resolveJob(intent,submit)
  assert.equal(await resolveJob({...intent,jobId:job},submit),'job2')
  assert.deepEqual(sent,[intent])
})
test('矛盾的版本、过期任务和迟到序号均不进入播放层',()=>{
  const cursor={revision:'r2',jobId:'j',seq:1}
  assert.equal(newer(cursor,{...cursor,seq:2,baseRevision:'r1'}),false)
  assert.equal(newer(cursor,{...cursor,seq:2,baseRevision:'r2'}),true)
})
test('播放器只使用核验过版本、ETag 与实际字节的同一份下载',async()=>{
  const response=(version,body)=>new Response(body,{headers:{'X-Revision':version,ETag:'"'+digest+'"'}})
  assert.equal(await (await verifiedBlob(response('r2',file),'r2',digest)).text(),'abcdef')
  await assert.rejects(verifiedBlob(response('r1',file),'r2',digest))
  await assert.rejects(verifiedBlob(response('r2','bad'),'r2',digest))
})
if(process.env.FP_RECOVERY_CONTRACT){
  test('共享重连投影的三种刷新路径与交错事件',async()=>{
    const c=JSON.parse(readFileSync(process.env.FP_RECOVERY_CONTRACT,'utf8'))
    for(const row of c.refresh){
      const calls=[]
      const original=c.exports[row.intent]
      const intent=restoreIntent(original?JSON.stringify({...intentFor('r2'),key:original.key,
        body:original.body,jobId:row.jobId??undefined}):null,'r2')
      if(intent){
        const jobId=await resolveJob(intent,async()=>{calls.push('POST /jobs');return original.response})
        calls.push('GET /jobs/'+jobId)
      }
      assert.deepEqual(calls,row.requests)
    }
    const cursor={revision:'r2',jobId:c.exports[0].response.jobId,seq:-1}
    const accepted=[]
    c.poll.forEach((event,index)=>{
      if(newer(cursor,event)){cursor.seq=event.seq;accepted.push(index)}
    })
    assert.deepEqual(accepted,c.accepted)
  })
}
