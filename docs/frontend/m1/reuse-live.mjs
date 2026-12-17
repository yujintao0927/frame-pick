// Explicit opt-in against one fresh loopback E01 runtime. No HTTP responses are mocked.
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {join} from 'node:path'
import {selectFiles,refresh,delay} from './importer.ts'
import {canProcess} from './upload.ts'

const [runtime,port]=process.argv.slice(2)
assert.ok(runtime&&/^\d{4,5}$/.test(port)&&Number(port)<=65535,'Expected runtime and loopback port')
const read=name=>readFileSync(join(runtime,name))
const sources=JSON.parse(read('sources/manifest.json')).sources
assert.equal(Object.keys(sources).sort().join(''),'abcdefghij')
const file=new File([read('sources/a.mov')],'renamed.mov')
const token=read('token').toString().trim()
const send=globalThis.fetch
const calls=[]
let authorized=true
globalThis.fetch=async(path,init)=>{
  const root='/api/v1/projects/synthetic-E01'
  assert.ok(path.startsWith(root+'/')&&!path.includes('undefined'))
  const headers=new Headers(init.headers)
  if(authorized)headers.set('Authorization','Bearer '+token)
  const response=await send('http://127.0.0.1:'+port+path,{...init,headers,redirect:'error'})
  calls.push({path:path.slice(root.length),method:init.method??'GET',status:response.status,
    body:await response.clone().json()})
  return response
}
const pick=(pause=false)=>selectFiles([file],sources,()=>{},pause)
const sync=()=>refresh(sources,()=>{})
assert.deepEqual(await sync(),{},'Use a new E01 runtime')
await pick(true)
assert.match((await sync()).a.progress,/1 块/)
await pick()
let row
for(let i=0;i<100;i++){
  row=(await sync()).a
  if(!row.polling)break
  await delay(200)
}
assert.ok(row.checked&&canProcess(row.checked.view,row.checked.verification))
const {uploadId,jobId,assetId}=row.checked.view
assert.ok(uploadId&&jobId&&assetId)
const start=calls.length
await pick()
await pick()
assert.deepEqual((await sync()).a,row)
const opened=calls.filter(c=>c.path==='/uploads'&&c.method==='POST')
assert.deepEqual(opened.map(c=>[c.status,c.body.state,c.body.parts.length]),
  [[201,'open',0],[200,'open',1],[200,'ready',4],[200,'ready',4]])
assert.ok(opened.every(c=>c.body.uploadId===uploadId))
assert.ok(opened.slice(2).every(c=>c.body.jobId===jobId&&c.body.assetId===assetId))
assert.equal(calls.filter(c=>c.method==='PUT').length,4)
assert.equal(calls.filter(c=>c.path.endsWith('/complete')).length,1)
assert.deepEqual(calls.slice(start).map(c=>c.method+' '+c.path),[
  'POST /uploads','GET /uploads/'+uploadId,'POST /uploads','GET /uploads/'+uploadId,
  'GET /uploads','GET /jobs/'+jobId,'GET /assets/'+assetId+'/verification'
])
authorized=false
await assert.rejects(pick(),{status:401,code:'LOGIN_REQUIRED'})
await assert.rejects(sync(),{status:401,code:'LOGIN_REQUIRED'})
assert.ok(calls.slice(-2).every(c=>c.status===401&&!('assetId' in c.body)&&!('uploadId' in c.body)))
authorized=true
assert.deepEqual((await sync()).a,row)
console.log('E01 reuse PASS',opened.map(c=>[c.status,c.body.state,Object.keys(c.body)]))
