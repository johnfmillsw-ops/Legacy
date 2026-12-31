// Shared Legacy brain. Home previews the layout. Identity binds the existing Radar data.
// Modified fsaverage5 geometry. Full FreeSurfer and Nilearn notices are embedded
// in the first 16 KiB of identity_cortex.bin. Keep them with the asset.
(() => {
"use strict";
const HEADER_LENGTH = 16384;
const MODEL_LENGTH = 1792754;
const vertexSource = `precision highp float;
attribute vec3 coord;
attribute vec4 normalAO;
uniform vec2 ratio;
uniform vec4 orbit;
uniform float pixels;
uniform float layer;
varying mediump float shine;
varying mediump float amount;
varying mediump float mask;
vec3 spin(vec3 p) {
    float u=orbit.x*p.x + orbit.y*p.z;
    float z=orbit.x*p.z - orbit.y*p.x;
    return vec3(u,p.y*orbit.z-z*orbit.w,z*orbit.z+p.y*orbit.w);
}
void main(){
    vec3 p = coord/320.-100.;
    float kind=floor(normalAO.w/64.);
    float ao=mod(normalAO.w,64.)/63.;
    vec3 localNormal = (normalAO.xyz - 128.)/126.;
    vec3 n=spin(localNormal);
    float face=clamp(n.z,0.,1.);
    float rim=pow(1.-face, 2.0);
    float key = max(0.,dot(n,vec3(-0.33,0.83,0.435)));
    float fill = max(0.,dot(n,vec3(0.87,0.37,-0.33)));
    float random=fract(dot(coord.xyz, vec3(0.06851,0.04631,0.03579)));
    float albedo=smoothstep(0.09,0.94,ao)*.85+.15;
    float geoLight=(.075+key*.72+fill*.60+rim*.88)*albedo + .43*pow(max(dot(n,vec3(-.39,.68,.62)),0.),12.)*albedo;
    p.y=p.y*.9 + 3.5;
    vec3 v = spin(p);
    float k=clamp(.97+v.z*.0016,.72,1.1);
    float size=kind<.5 ? 1. : .89;
    if (layer<0.5) {
        gl_PointSize=max(2.8,pixels*1.88*size);
        shine=geoLight*(.225 +.04*random)*k;
        amount=.68;
        mask=0.;
    } else if(layer<1.5) {
        gl_PointSize=max(1.70,pixels*.79*size) * (.88+.28*random);
        shine=(.11+.93*geoLight)*(.56+.68*random)*k;
        amount=shine;
        mask=1.;
        v.z+=2.5;
    } else {
        float z=fract(random*118.036);
        v+=n*(.3+13.*z*z*z);
        gl_PointSize=max(1.45,pixels*(.21+.48*random));
        shine= .57*(1.-.76*z)*albedo;
        amount=shine;
        mask=1.;
    }
    if (kind>1.5) shine*=.84*(.68+.32*smoothstep(-79.,-56.,p.y));
    if (kind>.5 && kind<1.5) shine*=.97;
    gl_Position=vec4(v.xy*ratio,-v.z/144.,1.);
    if (n.z<-.08 || (layer>1.5 && (kind>.5||ao<.53||n.z>.58))) gl_Position=vec4(4.,4.,1.,1.);
}
`;
const fragmentSource = `precision mediump float;
varying mediump float shine;
varying mediump float amount;
varying mediump float mask;
uniform vec3 tone;
void main(){
    vec2 tc=gl_PointCoord*2.-1.;
    float r=dot(tc,tc);
    if (r>1.) discard;
    float a=mix(1.,.70*exp(-r*4.8)+.30*(1.-smoothstep(.08,1.,r)),mask);
    gl_FragColor=vec4(tone*shine*a,amount*a);
}
`;

/* Legacy • anatomy renderer. Positions, lighting and translucent material pass. */
function makeCloud(layer, bytes) {
  const count=bytes.length/10;
  let gl=null, draw=null;
  const bindGL=()=>{
    const g=layer.getContext('webgl',{alpha:true,antialias:false,depth:true,premultipliedAlpha:true,powerPreference:'low-power'});
    if(!g)return false;
    function compile(t,code){
      const s=g.createShader(t);
      g.shaderSource(s,code); g.compileShader(s);
      if(!g.getShaderParameter(s,g.COMPILE_STATUS))throw Error(g.getShaderInfoLog(s));
      return s;
    }
    const program=g.createProgram();
    g.attachShader(program,compile(g.VERTEX_SHADER,vertexSource));
    g.attachShader(program,compile(g.FRAGMENT_SHADER,fragmentSource));
    g.bindAttribLocation(program,0,'coord');g.bindAttribLocation(program,1,'normalAO');
    g.linkProgram(program);
    if(!g.getProgramParameter(program,g.LINK_STATUS)) throw Error(g.getProgramInfoLog(program));
    g.useProgram(program);
    const buf=g.createBuffer();
    g.bindBuffer(g.ARRAY_BUFFER,buf);g.bufferData(g.ARRAY_BUFFER,bytes,g.STATIC_DRAW);
    g.enableVertexAttribArray(0);g.enableVertexAttribArray(1);
    g.vertexAttribPointer(0,3,g.UNSIGNED_SHORT,false,10,0);
    g.vertexAttribPointer(1,4,g.UNSIGNED_BYTE,false,10,6);
    const u={};
    for(const k of ['pixels','tone','ratio','layer','orbit'])u[k]=g.getUniformLocation(program,k);
    g.clearColor(0,0,0,0);g.enable(g.DEPTH_TEST);g.depthFunc(g.LEQUAL);g.blendFunc(g.ONE,g.ONE);
    draw=(a,b,c,d,px,tone)=>{
      g.viewport(0,0,layer.width,layer.height);
      g.depthMask(true);g.clear(g.COLOR_BUFFER_BIT|g.DEPTH_BUFFER_BIT);g.disable(g.BLEND);
      g.uniform2f(u.ratio,2*px/layer.width,2*px/layer.height);
      g.uniform1f(u.pixels,px);g.uniform3fv(u.tone,tone);g.uniform4f(u.orbit,a,b,c,d);
      g.uniform1f(u.layer,0);g.drawArrays(g.POINTS,0,count);
      g.depthMask(false);g.enable(g.BLEND);
      g.uniform1f(u.layer,1);g.drawArrays(g.POINTS,0,count);
      g.uniform1f(u.layer,2);g.drawArrays(g.POINTS,0,Math.floor(count/10));
    };
    gl=g;
    return true;
  };
  // A CPU path uses the same coordinates and normals if GPU rendering is unavailable.
  function bind2D(){
    const ctx=layer.getContext('2d',{alpha:true});
    const p=new Float32Array(count*8);
    for(let i=0,k=0;i<count;i++,k+=10){
      for(let j=0;j<3;j++)p[8*i+j]=(bytes[k+j*2]+256*bytes[k+j*2+1])/320-100;
      p[8*i+1]=p[8*i+1]*.9+3.5;
      for(let j=0;j<3;j++)p[8*i+3+j]=(bytes[k+6+j]-128)/126;
      p[8*i+6]=(bytes[k+9]%64)/63;
      p[8*i+7]=.62+bytes[k]*.0021;
    }
    let zx,shade,img;
    const idx=new Int32Array(count),val=new Float32Array(count),depth=new Float32Array(count);
    draw=(a,b,c,d,px,tone)=>{
      const w=layer.width,h=layer.height;
      if(!img||img.width!==w||img.height!==h){
        img=ctx.createImageData(w,h);zx=new Float32Array(w*h);shade=new Float32Array(w*h);
      }
      const buf=img.data;zx.fill(-150);shade.fill(0);buf.fill(0);
      const rad=Math.max(1,Math.min(6,Math.round(px*.76)));
      const r2=rad*rad;
      const dd=[];
      for(let y=-rad;y<=rad;y++)for(let x=-rad;x<=rad;x++)if(x*x+y*y<=r2)dd.push(y*w+x);
      let n=0;
      for(let i=0;i<p.length;i+=8){
        const x=p[i],y=p[i+1],z=p[i+2],u=p[i+3],v=p[i+4],t=p[i+5];
        const nx=a*u+b*t,nz=a*t-b*u,ny=c*v-d*nz,f=d*v+c*nz;
        if(f<-.08)continue;
        const xx=(w*.5+px*(a*x+b*z))|0,k=a*z-b*x;
        const yy=(h*.5-px*(y*c-d*k))|0;
        if(xx<rad||yy<rad||xx>=w-rad||yy>=h-rad)continue;
        const depth0=k*c+y*d,pos=yy*w+xx;
        if(zx[pos]>depth0+5)continue;
        const rim=(1-f)*(1-f);
        const light=(.10+.76*Math.max(0,-.33*nx+.83*ny+.44*f)+
          .50*Math.max(0,.87*nx+.37*ny-.33*f)+.79*rim)*p[i+6];
        const lum=15+light*226;
        idx[n]=pos;val[n]=lum*p[i+7];depth[n++]=depth0;
        for(let j=0;j<dd.length;j++){
          const h=pos+dd[j];
          if(zx[h]<depth0){zx[h]=depth0;shade[h]=lum*.26;}
        }
      }
      for(let i=0;i<n;i++){
        const k=idx[i]; if(depth[i]+2.6<zx[k]) continue;
        const v=val[i]; shade[k]+=v;
        if(px>2.5){
          const s=v*(px>4 ? 0.43:.21);
          shade[k-1]+=s;shade[k+1]+=s;shade[k-w]+=s;shade[k+w]+=s;
        }
      }
      for(let i=0;i<shade.length;i++){
        let light=shade[i];if(!light)continue;
        let a=Math.min(255,160+light*.75),v=light*255/a;
        buf[i*4]=v*tone[0];buf[i*4+1]=v*tone[1];buf[i*4+2]=v*tone[2];buf[i*4+3]=a;
      }
      ctx.putImageData(img,0,0);
    };
  }
  function software(){
    if(gl||!layer.getContext('2d')){
      const next=layer.cloneNode(false);layer.replaceWith(next);layer=next;gl=null;
    }
    bind2D();
  }
  try {if(!bindGL())software();}catch(_){software();}
  layer.addEventListener('webglcontextlost',e=>{e.preventDefault();});
  layer.addEventListener('webglcontextrestored',()=>{try{if(!bindGL())software();}catch(_){software();}window.dispatchEvent(new Event('resize'));});
  return {
    get layer(){return layer;},
    get gpu(){return !!gl;},
    paint(w,h,orbit,scale,tone,strength){
      const density=Math.min(window.devicePixelRatio||1,2.25,Math.sqrt((gl?2550000:750000)/(w*h)));
      const ww=Math.max(1,Math.round(w*density)),hh=Math.max(1,Math.round(h*density));
      if(layer.width!==ww||layer.height!==hh){layer.width=ww;layer.height=hh;}
      layer.style.opacity=String(strength);
      if(strength>0)draw(...orbit,scale*density,tone);
    }
  };
}

// Positions describe a legible concept map inside the shell. They are not brain localizations.
function makeNetwork(groups) {
    // Only the number of traits in each group is needed for the Home illustration.
    // The Identity view gets its full list from the server-rendered Radar JSON.
    const sizes = groups ? groups.map(g => g.traits.length) : [5, 5, 5, 6, 6, 6, 6, 6];
    const positions = [
        [-36,37,17], [0,49,-11], [37,36,-23], [58,10,5],
        [36,-11,24], [-3,-17,35], [-38,-8,-21], [-63,8,-1]
    ];
    const nodes = [{ type:0, label:'Identity', p:[0,11,0], index:0 }];
    sizes.forEach((size, g) => {
        const group = groups?.[g];
        const angle = 2*Math.PI*g/sizes.length;
        const a = positions[g] || [47*Math.cos(angle),15+34*Math.sin(angle),25*Math.cos(angle*3)];
        const parent = nodes.length;
        nodes.push({index:parent, type:1, key:group?.key, label:group?.label, p:a, group:g, num:g+1});
        for (let k=0; k<size; k++) {
            const trait = group?.traits[k];
            const u = k*2*Math.PI/size+.41*g-.95;
            nodes.push({
                index:nodes.length, type:2, parent, key:trait?.key, label:trait?.label, group:g, num:k+1,
                p:[a[0]*.92+20.8*Math.cos(u), a[1]*.92+16.9*Math.sin(u),
                   a[2]*.86+15.2*Math.cos(u+.8)+5*Math.sin(2*u)]
            });
        }
    });
    return nodes;
}
function orbitFor(yaw,pitch){return [Math.cos(yaw),Math.sin(yaw),Math.cos(pitch),Math.sin(pitch)]}
function mappedNodes(nodes,index,w,h,orbit,scale){
  const [a,b,c,d]=orbit;
  const focus=nodes[index].group;
  const active=nodes.filter(n=>n.type===0||(focus===undefined?n.type===1:n.group===focus));
  const compact=w<500;
  const list=active.map(n=>{
    const [x,y,z]=n.p, X=a*x+b*z,Z=a*z-b*x,Y=c*y-d*Z;
    let r=(n.type===0?16:n.type===1?13:11.5)*(compact ? 0.86:1);
    return {i:n.index, x:w/2+X*scale,y:h/2-Y*scale,z:Z*c+y*d,r};
  });
  // Keep touch targets readable as nodes pass in front of one another.
  const pad=compact?8:11;
  for(let k=0;k<18;k++){
    for(let i=0;i<list.length;i++){
      const v=list[i];
      for(let j=i+1;j<list.length;j++){
        const u=list[j],dx=u.x-v.x||.001,dy=u.y-v.y||.001,len=Math.hypot(dx,dy),gap=v.r+u.r+pad-len;
        if(gap<=0)continue;
        const q=gap/len,f=i===0?0:.5;
        u.x+=dx*q*(1-f);u.y+=dy*q*(1-f);v.x-=dx*q*f;v.y-=dy*q*f;
      }
    }
    for(const v of list){
      const p=v.r+3;
      v.x=Math.max(p,Math.min(w-p,v.x));v.y=Math.max(p,Math.min(h-p,v.y));
    }
  }
  return list;
}

// Both views use the same projected node positions. Only Identity offers individual targets.
function paintNetwork(ctx, nodes, points, selected, hovered, w, h, orbit, scale, ink) {
    const parents = new Map(points.map(p => [p.i,p]));
    const [a,b,c,d] = orbit;
    const compact = w < 500;
    const dark = '#060606';

    function circle(x,y,r,color,alpha,outline=0) {
        ctx.beginPath();
        ctx.arc(x,y,r,0,2*Math.PI);
        ctx.globalAlpha = alpha;
        ctx.fillStyle = color;
        ctx.fill();
        if(outline) {
            ctx.strokeStyle=ink;
            ctx.lineWidth=outline;
            ctx.stroke();
        }
    }

    function line(start,x,y,alpha,thickness,curve) {
        ctx.beginPath();
        ctx.moveTo(start.x,start.y);
        if(curve) {
            const dx=x-start.x,dy=y-start.y;
            ctx.quadraticCurveTo(start.x+dx*.50+dy*.058,start.y+dy*.50-dx*.058,x,y);
        } else ctx.lineTo(x,y);
        ctx.globalAlpha=.44;
        ctx.strokeStyle=dark;
        ctx.lineWidth=thickness+1.7;
        ctx.stroke();
        ctx.globalAlpha=alpha;
        ctx.strokeStyle=ink;
        ctx.lineWidth=thickness;
        ctx.stroke();
    }

    if(!selected) {
        for(const n of nodes) {
            if(n.type!==2)continue;
            const parent=parents.get(n.parent);
            if(!parent)continue;
            const [x,y,z]=n.p;
            const X=a*x+b*z,Z=a*z-b*x,Y=c*y-d*Z;
            const px=w/2+X*scale,py=h/2-Y*scale;
            if(px<3||py<3||px>w-3||py>h-3)continue;
            let alpha=.64+.21*Math.max(-1,Math.min(1,(Z*c+y*d)/45));
            if(points.some(p=>Math.hypot(p.x-px,p.y-py)<p.r+4))alpha*=.25;
            line(parent,px,py,alpha*.78,.85,false);
            circle(px,py,compact?3.5:5.6,dark,.48);
            circle(px,py,compact?1.9:2.6,ink,Math.min(.98,alpha+.2));
        }
    }
    for(const p of points) {
        const n=nodes[p.i];
        if(!n.type)continue;
        const active=p.i===selected||p.i===hovered;
        line(parents.get(n.parent||0),p.x,p.y,active ? 0.99:n.type===1 ? 0.65:.8,active?1.65:1,true);
    }
    for (const p of points) {
        // Keep the projection and touch targets independent of the visible dot size.
        if (p.i === 0) continue;
        const active = p.i === selected || p.i === hovered;
        const radius = preview ? 5 : p.r * (active ? .59 : .43);
        const rim = preview ? 9 : radius + (active ? 4.5 : 3.5);
        circle(p.x, p.y, rim, dark, active ? .90 : .64, active ? 1.6 : 1);
        circle(p.x, p.y, radius, ink, .97);
    }
    ctx.globalAlpha=1;
}

const script = document.currentScript;
const byId = id => document.getElementById(id);
const ctrl = suffix => byId('psychBrain' + suffix);
const canvas = ctrl('') || byId('homeBrain');
if (!canvas || canvas.dataset.identityOrbit) return;
const preview = canvas.id === 'homeBrain';
const stage = preview ? canvas.parentElement : ctrl('Stage');
const anatomy = byId(preview ? 'homeAnatomy' : 'psychAnatomy');
const raw = preview ? null : byId('psychRadarData');
if (!stage || !anatomy || (!preview && !raw)) return;
const ctx = canvas.getContext('2d');
if (!ctx) return;
const groups = preview ? null : JSON.parse(raw.textContent);
if (!preview && !Array.isArray(groups)) return;
canvas.dataset.identityOrbit = '1';
const graph = makeNetwork(groups);
const reduced = window.matchMedia('(prefers-reduced-motion: reduce)');
const pointers = new Map();
const clamp = (n,low,high) => Math.max(low,Math.min(high,n));
const startYaw=.22, startPitch=.10;
let width=0, height=0, orbitLayer=null, loading=false, failed=false;
let yaw=startYaw, pitch=startPitch, zoom=1, selected=0, hover=-1, points=[];
const tint='#fffefa', tone=[1,.985,.955];
let percent=86, lastOpacity=86, nodesOn=true;
let spinning=!reduced.matches, visible=!window.IntersectionObserver, frame=0, last=0;
let moved=0, priorSpin=false, surfaceDirty=true, overlayDirty=true;

function setStatus(message) {
    if (preview) return;
    ctrl('Status').textContent=message;
    ctrl('Status').hidden=!message;
}

function pressed(id,on,label) {
    const el=ctrl(id);
    el.setAttribute('aria-pressed',String(on));
    el.setAttribute('aria-label',label);
    el.title=label;
}

function updateTools() {
    if (preview) return;
    pressed('Rotate',spinning,spinning?'Pause rotation':'Start rotation');
    pressed('Nodes',nodesOn,nodesOn?'Hide nodes':'Show nodes');
    pressed('Shell',!!percent,percent?'Hide anatomy':'Show anatomy');
    ctrl('Minus').disabled=zoom<=.6;
    ctrl('Plus').disabled=zoom>=2.5;
    ctrl('Opacity').value=percent;
    ctrl('Percent').textContent=percent+'%';
    ctrl('Shell').disabled=ctrl('Opacity').disabled=ctrl('Nodes').disabled=!orbitLayer;
    const n=graph[selected];
    const label=n.type===2?groups[n.group].label+' · '+n.label:n.label;
    ctrl('Help').textContent=!nodesOn?'Drag to rotate · Pinch or scroll to zoom':
        !selected?'Drag to rotate · Pinch or scroll to zoom · Select a node':
        n.type===1 ? label+' · Select a trait to see available evidence' :
        label+' · Select Overview to return';
}

function tooltip() {
    if (preview) return;
    const tip=ctrl('Tip'),p=points.find(v=>v.i===hover);
    tip.hidden=!p;
    if(!p)return;
    tip.textContent=graph[p.i].label;
    const half=tip.offsetWidth/2+3;
    tip.style.left=clamp(p.x,half,width-half)+'px';
    tip.style.top=(p.y<62?p.y+p.r+47:p.y-p.r-9)+'px';
}

function render(full) {
    if(!width||!height||stage.hidden)return;
    const orbit=orbitFor(yaw,pitch);
    const scale=Math.min(width/208,height/181)*zoom;
    if(full&&orbitLayer) orbitLayer.paint(width,height,orbit,scale,tone,percent/100);
    // Shrink the whole diagram together for the preview. On Identity the
    // drawing coordinates stay in CSS pixels for mouse, touch and pen input.
    const density = preview ? Math.min(width/460, height/395, 1) : 1;
    const w=width/density, h=height/density, units=scale/density;
    points=nodesOn ? mappedNodes(graph,selected,w,h,orbit,units) : [];
    ctx.setTransform(canvas.width/w,0,0,canvas.height/h,0,0);
    ctx.clearRect(0,0,w,h);
    if(nodesOn) paintNetwork(ctx,graph,points,selected,hover,w,h,orbit,units,tint);
    tooltip();
}

function canDraw() {
    return visible&&!stage.hidden&&!document.hidden&&width>0&&height>0;
}
function rotating() {
    return spinning&&hover<0&&!pointers.size;
}
function queue() {
    if(!frame&&canDraw()&&(surfaceDirty||overlayDirty||rotating()))
        frame=requestAnimationFrame(step);
}
function invalidate(full=true) {
    surfaceDirty=surfaceDirty||full;
    overlayDirty=true;
    queue();
}
function step(time) {
    frame=0;
    if(!canDraw()){last=0;return;}
    const dt=last?time-last:0;
    const interval = orbitLayer && !orbitLayer.gpu ? (preview ? 66 : 55) : (preview ? 48 : 32);
    if(rotating()&&(!last||dt>=interval)) {
        yaw=(yaw+.00014*Math.min(dt,80))%(2*Math.PI);
        last=time;surfaceDirty=true;
    }
    if(surfaceDirty||overlayDirty) {
        render(surfaceDirty);
        surfaceDirty=overlayDirty=false;
    }
    queue();
}

function resize() {
    if(stage.hidden)return;
    const r=canvas.getBoundingClientRect();
    width=Math.round(r.width);height=Math.round(r.height);
    if(!width||!height)return;
    const dpr=Math.min(window.devicePixelRatio||1,2.5);
    const x=Math.round(width*dpr),y=Math.round(height*dpr);
    if(canvas.width!==x||canvas.height!==y){canvas.width=x;canvas.height=y;}
    invalidate();
}

// The two pages share a versioned, cacheable model. No profile request is made here.
async function loadSurface() {
    if(loading||orbitLayer||failed||!visible||stage.hidden||document.hidden)return;
    loading=true;
    const wait=setTimeout(()=>setStatus('Loading 3D anatomy…'),300);
    try {
        const url=new URL(script.dataset.anatomy,document.baseURI);
        if(url.origin!==location.origin)throw new Error('asset origin');
        const response = await fetch(url.href, {
            mode:'same-origin', credentials:'omit', referrerPolicy:'no-referrer',
            priority:preview ? 'low' : 'auto'
        });
        if(!response.ok)throw new Error('asset unavailable');
        const bytes=new Uint8Array(await response.arrayBuffer());
        if(bytes.length!==MODEL_LENGTH||bytes[0]!==76||bytes[1]!==51)throw new Error('unexpected anatomy');
        // The interleaved points let a small preview draw a lighter sample
        // from the same anatomy file used by the full-size viewer.
        const count = preview ? 86000 : (MODEL_LENGTH-HEADER_LENGTH)/10;
        orbitLayer = makeCloud(anatomy, bytes.subarray(HEADER_LENGTH,HEADER_LENGTH+count*10));
        setStatus('');
    } catch (_) {
        failed=true;
        nodesOn=true;
        setStatus('The anatomy could not load. You can still explore the nodes or reload to retry.');
    } finally {
        clearTimeout(wait);loading=false;
        updateTools();invalidate();
    }
}
function wake() {
    last=0;
    if(!visible||stage.hidden||document.hidden){
        if(frame)cancelAnimationFrame(frame);
        frame=0;return;
    }
    resize();loadSurface();
}
function spin(on) {
    spinning=on;last=0;
    if (!preview) pressed('Rotate',on,on?'Pause rotation':'Start rotation');
    queue();
}
function setHover(i) {
    if(hover===i)return;
    hover=i;last=0;
    if(i<0)ctrl('Tip').hidden=true;
    invalidate(false);
}
// Home remains a normal link to Identity. Its preview never captures a gesture.
if (!preview) {
    function select(i,notify) {
        const node=graph[i];
        if(!node)return;
        if(notify||i!==selected)spin(false);
        selected=i;nodesOn=true;hover=-1;
        updateTools();invalidate(false);
        if(notify)canvas.dispatchEvent(new CustomEvent('legacy:brain-select',{
            bubbles:true,detail:{type:node.type,key:node.key,groupKey:groups[node.group]?.key}
        }));
    }
    // Radar fires sync for the overview on initialization. Keep auto-rotation on for that case.
    canvas.addEventListener('legacy:brain-sync',e=>{
        const key=e.detail?.key;
        const i=key==null?0:graph.findIndex(n=>n.key===key);
        if(i>=0)select(i,false);
    });

    function hit(e) {
        const r=canvas.getBoundingClientRect();
        const x=(e.clientX-r.left)*width/r.width,y=(e.clientY-r.top)*height/r.height;
        let i=-1,dist=Infinity;
        for(const p of points){
            if (p.i === 0 && selected === 0) continue;
            const d=Math.hypot(x-p.x,y-p.y);
            if(d<=Math.max(e.pointerType==='touch'?22:17,p.r+4)&&d<dist){i=p.i;dist=d;}
        }
        return i;
    }
    function turn(dx,dy) {
        if(!width||!height)return;
        yaw+=dx*Math.PI*1.4/width;
        pitch=clamp(pitch+dy*Math.PI/height,-Math.PI/2,Math.PI/2);
        invalidate();
    }
    function magnify(factor) {
        zoom=clamp(zoom*factor,.6,2.5);
        ctrl('Minus').disabled=zoom<=.6;
        ctrl('Plus').disabled=zoom>=2.5;
        invalidate();
    }
    function span() {
        const [a,b]=Array.from(pointers.values());
        return a&&b?Math.max(1,Math.hypot(a.x-b.x,a.y-b.y)):1;
    }
    canvas.addEventListener('pointerdown',e=>{
        if(e.button!==0||pointers.size>=2)return;
        if(!pointers.size){priorSpin=spinning;moved=0;}else moved=100;
        spin(false);setHover(-1);
        pointers.set(e.pointerId,{x:e.clientX,y:e.clientY});
        canvas.setPointerCapture(e.pointerId);canvas.style.cursor='grabbing';
    });
    canvas.addEventListener('pointermove',e=>{
        const prev=pointers.get(e.pointerId);
        if(!prev){
            if(!pointers.size&&e.pointerType!=='touch'){
                setHover(hit(e));canvas.style.cursor=hover>=0?'pointer':'grab';
            }
            return;
        }
        const d=span(),dx=e.clientX-prev.x,dy=e.clientY-prev.y;
        moved+=Math.hypot(dx,dy);
        prev.x=e.clientX;prev.y=e.clientY;
        if(pointers.size===2)magnify(span()/d);
        else if(moved>4)turn(dx,dy);
    });
    function release(e) {
        if(!pointers.delete(e.pointerId)||pointers.size)return;
        canvas.style.cursor='grab';
        if(moved<6&&e.type==='pointerup'){
            const i=hit(e);
            if(i>=0)select(i,true);else spin(priorSpin);
        }
    }
    for(const key of ['pointerup','pointercancel','lostpointercapture'])canvas.addEventListener(key,release);
    canvas.addEventListener('pointerleave',()=>{if(!pointers.size)setHover(-1);});
    canvas.addEventListener('wheel',e=>{
        if(!e.deltaY)return;
        const delta=e.deltaY*(e.deltaMode===1?16:1);
        if((zoom<=.6&&delta>0)||(zoom>=2.5&&delta<0))return;
        e.preventDefault();setHover(-1);magnify(Math.exp(clamp(-delta*.0016,-.27,.27)));
    },{passive:false});

    function reset() {
        yaw=startYaw;pitch=startPitch;zoom=1;
        percent=lastOpacity=86;nodesOn=true;select(0,true);
        spin(!reduced.matches);invalidate();
    }
    canvas.addEventListener('keydown',e=>{
        if(e.metaKey||e.altKey||e.ctrlKey)return;
        const dir={ArrowLeft:[-20,0],ArrowRight:[20,0],ArrowUp:[0,-16],ArrowDown:[0,16]}[e.key];
        if(dir){spin(false);setHover(-1);turn(...dir);}
        else if(e.key==='+'||e.key==='=')magnify(1.15);
        else if(e.key==='-')magnify(1/1.15);
        else if(e.key==='Home')reset();
        else if(e.key===' '){setHover(-1);spin(!spinning);}
        else if(e.key==='Escape')select(graph[selected].parent||0,true);
        else if(/^[1-9]$/.test(e.key)){
            const node=graph.find(n=>n.num===Number(e.key)&&(selected===0?n.type===1:
                n.type===2&&n.group===graph[selected].group));
            if(node)select(node.index,true);
        }else return;
        e.preventDefault();
    });
    function opacity(p) {
        percent=p;
        if(p)lastOpacity=p;else nodesOn=true;
        updateTools();invalidate();
    }
    ctrl('Rotate').onclick=()=>{setHover(-1);spin(!spinning);};
    ctrl('Reset').onclick=reset;
    ctrl('Plus').onclick=()=>magnify(1.15);
    ctrl('Minus').onclick=()=>magnify(1/1.15);
    ctrl('Opacity').oninput=e=>opacity(+e.target.value);
    ctrl('Shell').onclick=()=>opacity(percent?0:lastOpacity);
    ctrl('Nodes').onclick=()=>{
        hover=-1;nodesOn=!nodesOn;
        if(!nodesOn&&!percent)percent=lastOpacity;
        updateTools();invalidate();
    };
    ctrl('View').addEventListener('click',wake);
    byId('psychRadarView').addEventListener('click',wake);
}

if(window.ResizeObserver)new ResizeObserver(resize).observe(canvas);
if(window.IntersectionObserver)new IntersectionObserver(entries=>{
    visible=entries[entries.length-1].isIntersecting;
    wake();
}).observe(canvas);
window.addEventListener('resize',resize);
document.addEventListener('visibilitychange',wake);
if(reduced.addEventListener)reduced.addEventListener('change',e=>{if(e.matches)spin(false);});
updateTools();wake();
canvas.dispatchEvent(new CustomEvent('legacy:brain-ready',{bubbles:true}));

})();
