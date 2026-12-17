import {readFileSync} from 'node:fs'
import {join} from 'node:path'
import {defineConfig} from 'vite'
import {appendFileSync} from 'node:fs'

// Only the isolated development server can read the runtime credential.
const runtime=process.env.FP_E01_RUNTIME
const port=Number(process.env.FP_E01_PORT || 18761)
const prefix='/api/v1/projects/synthetic-E01'
export default defineConfig({
  build:{rollupOptions:{input:['index.html','e01.html','manual.html']}},
  server:{
    host:'127.0.0.1',strictPort:true,cors:false,
    proxy:runtime ? {
      [prefix]:{target:'http://127.0.0.1:'+port,changeOrigin:true,
        configure(proxy){
          if(process.env.FP_E01_TRACE!=='1')return
          proxy.on('proxyRes',(response,req)=>{
            const path=req.url.slice(prefix.length)
            if(!/^\/(jobs$|jobs\/export-|artifacts\/|edits$)/.test(path))return
            const line={method:req.method,path,key:req.headers['idempotency-key'],status:response.statusCode,
              revision:response.headers['x-revision']}
            appendFileSync(join(runtime,'requests.jsonl'),JSON.stringify(line)+'\n')
          })
        }}
    } : {}
  },
  plugins:[{
    name:'e01-local',
    configureServer(server){
      server.middlewares.use((req,res,next)=>{
        if(!req.url.startsWith(prefix)&&req.url!=='/e01-manifest')return next()
        const host=req.headers.host
        if(!runtime || !/^127\.0\.0\.1:\d+$/.test(host) ||
          (req.headers.origin && req.headers.origin!=='http://'+host) ||
          (req.headers['sec-fetch-site'] && !['same-origin','none'].includes(req.headers['sec-fetch-site']))){
          res.writeHead(403).end('Local E01 session required')
          return
        }
        if(req.url==='/e01-manifest'){
          const manifest=JSON.parse(readFileSync(join(runtime,'sources','manifest.json'),'utf8'))
          res.writeHead(200,{'Content-Type':'application/json','Cache-Control':'no-store'})
          res.end(JSON.stringify(manifest.sources))
        }else{
          delete req.headers.cookie
          req.headers.authorization='Bearer '+readFileSync(join(runtime,'token'),'utf8').trim()
          next()
        }
      })
    }
  }]
})
