import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import contract from './caption-history.json' with {type:'json'}

const read=file=>JSON.parse(readFileSync(file,'utf8'))
const e=read(process.argv[2])
if(process.env.FP_HISTORY_CONTRACT)assert.deepEqual(contract,read(process.env.FP_HISTORY_CONTRACT))
assert.deepEqual(e.save.body,contract.save)
assert.deepEqual(e.save.receipt,contract.saveReceipt)
assert.deepEqual(e.saved.snapshot,contract.r3)
assert.deepEqual(e.restored.snapshot,contract.r3)
assert.deepEqual(e.undoWrite,{request:contract.undo,receipt:contract.undoReceipt,current:'r4'})
assert.deepEqual(e.undo.snapshot,contract.r4)
assert.deepEqual(e.afterReload.snapshot,contract.r4)
for(const id of ['r2','r3']){
  const current=contract.r4.caption.displayText
  assert.deepEqual(e[id],{text:id==='r2'?current:contract.r3.caption.displayText,current:'r4',saved:current})
}
if(e.conflict){
  assert.deepEqual(e.conflict.body,contract.save)
  assert.notEqual(e.conflict.key,e.save.key)
  assert.equal(e.conflict.receipt.code,'REVISION_CONFLICT')
  assert.equal(e.conflict.receipt.currentRevision,'r3')
  assert.deepEqual(e.late.snapshot,contract.r4)
  assert.deepEqual(e.lateWrite,{request:contract.save,receipt:contract.saveReceipt,current:'r4'})
}
assert.deepEqual(e.requests.map(r=>[r.method,r.path,r.status]),
  (e.conflict?[200,409,200]:[200,200]).map(status=>['POST','/edits',status]))
