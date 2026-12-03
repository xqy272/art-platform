// Fixed renderer adapter: all effect data is pinned locally, and the browser
// only receives allowlisted files via Playwright's in-process routes.
'use strict';
const { chromium } = require('playwright-core');
const { createHash } = require('node:crypto');
const fs = require('node:fs/promises');
const path = require('node:path');
const lock = require('./runtime.lock.json');
const origin = 'http://studio-effects.invalid';
const type = { '.js': 'text/javascript', '.wasm': 'application/wasm', '.png': 'image/png' };
const hostRoot = process.env.ART_WORKBENCH_EFFEKSEER_RUNTIME || path.join(__dirname, '..', 'tools', lock.renderer);

async function loadFiles(stages) {
    const files = new Map();
    const sheets = Object.fromEntries(stages.filter(s=>s.sheet).map(s=>[s.file,lock.sheets[s.file]]));
    const particleFiles = stages.some(s=>!s.sheet) ? [['sha256',hostRoot,lock.release.files],['sha1',hostRoot,lock.materials.files]] : [];
    for (const [method, root, entries] of [...particleFiles,['sha256',__dirname,sheets]]) {
        for (const [name, expected] of Object.entries(entries)) {
            const body = await fs.readFile(path.join(root, name));
            const hash = createHash(method);
            if (method === 'sha1') hash.update(`blob ${body.length}\0`);
            if (hash.update(body).digest('hex') !== expected) throw Error('locked effect file differs: ' + name);
            files.set('/' + name, {body, contentType: type[path.extname(name)] || 'application/octet-stream'});
        }
    }
    files.set('/', {body:'<!doctype html><meta charset="utf-8">'+(particleFiles.length?'<script src="/effekseer.js"></script>':'')+'<canvas></canvas>',
        contentType:'text/html; charset=utf-8'});
    return files;
}

async function draw({width,height,stages}) {
    const canvas = document.querySelector('canvas');
    canvas.width = width; canvas.height = height;
    const exportCanvas = document.createElement('canvas');
    exportCanvas.width=width; exportCanvas.height=height;
    const exportContext = exportCanvas.getContext('2d');
    exportContext.imageSmoothingQuality='high';
    const opacity = (stage,i) => stage.fade_out_ms ? Math.min(1,stage.duration_ms*(stage.count-1-i)/(stage.count*stage.fade_out_ms)) : 1;
    const position = (stage,i) => {
        const t=i/Math.max(stage.count-1,1);
        return [stage.x_from+(stage.x_to-stage.x_from)*t,stage.y_from+(stage.y_to-stage.y_from)*t];
    };
    const wait = start => new Promise((resolve,reject) => {
        const timer = setTimeout(() => reject(Error('effect load timeout')), 8000);
        start(value=>{clearTimeout(timer);resolve(value);}, error=>{clearTimeout(timer);reject(Error(String(error)));});
    });
    const worldHeight = 10.125, worldWidth = worldHeight * width / height;
    let ctx,gl;
    if(stages.some(stage=>!stage.sheet)){
        gl = canvas.getContext('webgl2',{alpha:true,premultipliedAlpha:true,preserveDrawingBuffer:true});
        if (!gl) throw Error('WebGL2 unavailable');
        await wait((ok,fail)=>effekseer.initRuntime('/effekseer.wasm',ok,fail));
        ctx = effekseer.createContext();ctx.init(gl);
        ctx.setProjectionOrthographic(worldWidth,worldHeight,0.1,100);
        ctx.setCameraLookAt(0,0,16,0,0,0,0,1,0);
    }
    const loaded = new Map();
    const atlases = new Map();
    async function drawSheet(stage) {
        const sheet=stage.sheet, [w,h]=sheet.cell;
        if(!atlases.has(stage.file)){
            const atlas=new Image();atlas.src='/'+stage.file;await atlas.decode();
            if(atlas.width!==sheet.columns*w||atlas.height!==Math.ceil(sheet.frames/sheet.columns)*h)throw Error('effect atlas dimensions differ');
            atlases.set(stage.file,atlas);
        }
        const atlas=atlases.get(stage.file);
        const order=Array.from({length:sheet.frames},(_,i)=>i).filter(i=>!sheet.skip?.includes(i));
        const scale=stage.scale*height/sheet.reference_height;
        const dx=(stage.x_to-stage.x_from)*width,dy=(stage.y_to-stage.y_from)*height;
        const heading=(sheet.orient_to_path ? Math.atan2(dy,dx)-Math.PI/2 : 0)+stage.rotation_deg*Math.PI/180;
        const tinted=new Map();
        function drawTile(index){
            const x=index%sheet.columns*w,y=Math.floor(index/sheet.columns)*h;
            if(stage.tint==='#FFFFFF'){
                exportContext.drawImage(atlas,x,y,w,h,-sheet.anchor[0],-sheet.anchor[1],w,h);
                return;
            }
            if(!tinted.has(index)){
                const tile=document.createElement('canvas');tile.width=w;tile.height=h;
                const tileContext=tile.getContext('2d');tileContext.drawImage(atlas,x,y,w,h,0,0,w,h);
                const pixels=tileContext.getImageData(0,0,w,h),rgb=stage.tint.slice(1).match(/../g).map(x=>parseInt(x,16)/255);
                for(let p=0;p<pixels.data.length;p+=4)for(let c=0;c<3;c++)pixels.data[p+c]*=rgb[c];
                tileContext.putImageData(pixels,0,0);tinted.set(index,tile);
            }
            exportContext.drawImage(tinted.get(index),-sheet.anchor[0],-sheet.anchor[1]);
        }
        for(let i=0;i<stage.count;i++){
            const t=(stage.source_start_ms+stage.source_duration_ms*i/stage.count)*sheet.fps/1000;
            const index=order[sheet.loop?Math.floor(t)%order.length:Math.floor(t)];
            const [x,y]=position(stage,i);
            exportContext.clearRect(0,0,width,height);
            if(index!==undefined){
                exportContext.save();exportContext.globalAlpha=opacity(stage,i);
                exportContext.translate((.5+x)*width,(.5+y)*height);exportContext.rotate(heading);exportContext.scale(scale,scale);
                drawTile(index);exportContext.restore();
            }
            await saveEffectFrame(stage.offset+i,exportCanvas.toDataURL('image/png'));
        }
    }
    for (const stage of stages) {
        if(stage.sheet){await drawSheet(stage);continue;}
        if (!loaded.has(stage.file)) {
            const effect = await wait((ok,fail)=>{ const value = ctx.loadEffect('/'+stage.file,1,()=>ok(value),fail); });
            loaded.set(stage.file,effect);
        }
        const handle = ctx.play(loaded.get(stage.file),stage.x_from*worldWidth,-stage.y_from*worldHeight,0);
        if (!handle) throw Error('effect preset is not playable');
        handle.setRandomSeed(stage.seed);
        handle.setScale(stage.scale,stage.scale,stage.scale);
        if (stage.rotation_deg) handle.setRotation(0,0,-stage.rotation_deg*Math.PI/180);
        if (stage.tint !== '#FFFFFF') {
            const rgb = stage.tint.slice(1).match(/../g).map(x=>parseInt(x,16));
            handle.setAllColor(...rgb,255);
        }
        // Keep authored simulation time independent from the delivery clock.
        // Advance in whole simulation ticks when skipping or accelerating.
        let simulated = 0;
        const advance = target => {
            while (simulated+1<=target) {ctx.update(1);simulated++;}
            if (simulated<target) {ctx.update(target-simulated);simulated=target;}
        };
        for (let i=0; i<stage.count; i++) {
            const [x,y] = position(stage,i);
            handle.setLocation(x*worldWidth,-y*worldHeight,0);
            advance((stage.source_start_ms+stage.source_duration_ms*(i+1)/stage.count)*.06);
            gl.viewport(0,0,width,height);
            gl.clearColor(0,0,0,0);
            gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
            ctx.draw();
            if(stage.fade_out_ms){
                exportContext.clearRect(0,0,width,height);
                exportContext.save();exportContext.globalAlpha=opacity(stage,i);
                exportContext.drawImage(canvas,0,0);
                exportContext.restore();
            }
            await saveEffectFrame(stage.offset+i,(stage.fade_out_ms?exportCanvas:canvas).toDataURL('image/png'));
        }
        ctx.stopAll();
        ctx.update(1);
    }
}

async function main() {
    const [input,out,channel] = process.argv.slice(2);
    const {width,height,stages} = JSON.parse(await fs.readFile(input,'utf8'));
    const expected = new Set();
    for (const stage of stages) {
        const preset = lock.presets[stage.preset];
        if (!Object.hasOwn(lock.presets,stage.preset) || !preset) throw Error('unknown effect preset');
        stage.file = preset.file;
        stage.sheet = preset.sheet;
        for (let i=0;i<stage.count;i++) expected.add(stage.offset+i);
    }
    const files = await loadFiles(stages);
    const browser = await chromium.launch({channel,headless:true,chromiumSandbox:true,timeout:15000});
    const timeout = setTimeout(()=>browser.close().catch(()=>{}),60000);
    try {
        const context = await browser.newContext({serviceWorkers:'block',acceptDownloads:false});
        await context.route('**/*', async route => {
            const url = new URL(route.request().url());
            const file = url.origin === origin && !url.search && files.get(url.pathname);
            if (file) await route.fulfill(file);
            else await route.abort();
        });
        const page = await context.newPage();
        await page.exposeFunction('saveEffectFrame',async (index, data) => {
            const header = 'data:image/png;base64,';
            if (!expected.delete(index) || typeof data!=='string' || !data.startsWith(header) || data.length>width*height*8+65536) {
                throw Error('unexpected rendered frame');
            }
            const name = `frame_${String(index).padStart(4,'0')}.png`;
            await fs.writeFile(path.join(out,name),Buffer.from(data.slice(header.length),'base64'),{flag:'wx'});
        });
        await page.goto(origin,{timeout:15000});
        await page.evaluate(draw,{width,height,stages});
        if (expected.size) throw Error('missing rendered frames');
    } finally {
        clearTimeout(timeout);
        await browser.close();
    }
}

main().catch(error=>{console.error(String(error));process.exitCode=1;});
