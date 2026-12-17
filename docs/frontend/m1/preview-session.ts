import {initialHead,optionsFor,previewOrder,readDraft,type Answer,type Draft,type Sample} from './manual.ts'

type Action={index:number,answer?:Answer}
type Drafts=Map<number,Draft>

// Tokens are private to a displayed choice. A ticket never carries caller-supplied results.
export class PreviewSession{
  #actions=new WeakMap<object,Action>()
  #pending?:{ticket:symbol,drafts:Drafts}
  #saved:Drafts=new Map()
  #sample:Sample
  #head
  #generation=1

  constructor(sample:Sample){
    this.#sample=sample
    this.#head=initialHead(sample)
  }

  reset(sample:Sample,head=initialHead(sample)){
    this.#generation++
    this.#actions=new WeakMap()
    this.#pending=undefined
    this.#saved.clear()
    this.#sample=sample
    this.#head=structuredClone(head)
  }

  current(index:number){
    return readDraft(this.#sample,this.#sample.cases[index],this.#generation,this.#saved.get(index),this.#head)
  }

  get pending(){return this.#pending?.ticket}

  controls(index:number){
    const issue=(answer?:Answer)=>{
      const token={}
      this.#actions.set(token,{index,answer:structuredClone(answer)})
      return {token,answer}
    }
    const buttons=optionsFor(this.#sample,this.#sample.cases[index]).map(issue)
    if((this.#pending?.drafts??this.#saved).has(index))buttons.push(issue())
    return buttons
  }

  start(token:object){
    const action=this.#actions.get(token)
    if(!action)return 'staleAction'
    this.#actions.delete(token)
    const drafts=new Map(this.#pending?.drafts??this.#saved)
    this.#pending=undefined
    const {index,answer}=action
    if(answer){
      drafts.set(index,{generation:this.#generation,head:structuredClone(this.#head),answer})
    }else{
      this.#actions=new WeakMap()
      drafts.delete(index)
    }
    if(!previewOrder(this.#sample,[...drafts.values()].map(d=>d.answer)))return 'conflict'
    const ticket=Symbol()
    this.#pending={ticket,drafts}
    return ticket
  }

  finish(ticket:symbol){
    if(!this.#pending || this.#pending.ticket!==ticket)return false
    this.#saved=this.#pending.drafts
    this.#pending=undefined
    this.#actions=new WeakMap()
    return true
  }
}
