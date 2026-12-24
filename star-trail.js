(() => {
  const host = window.parent;
  const document = host.document;
  let canvas = null, dispose;
  function attach() {
    if (canvas?.isConnected) return;
    const next = document.querySelector(".tl-backdrop canvas");
    if (canvas === next) return;
    dispose?.();
    canvas = next;
    dispose = canvas ? startOrbit(host, canvas) : undefined;
  }
  // Streamlit can replace the backdrop element without remounting other widgets.
  const observer = new host.MutationObserver(attach);
  function cleanup() {
    if (host.truthLensOrbitCleanup !== cleanup) return;
    observer.disconnect();
    dispose?.();
    delete host.truthLensOrbitCleanup;
  }
  host.truthLensOrbitCleanup?.();
  host.truthLensOrbitCleanup = cleanup;
  window.addEventListener("pagehide", cleanup, {once:true});
  observer.observe(document.querySelector("main") || document.body, {
    childList:true, subtree:true,
  });
  attach();
})();

function startOrbit(host, canvas) {
  const document = host.document;
  const ctx = canvas.getContext("2d", {alpha: false});
  if (!ctx) return;
  canvas.dataset.active = "true";
  const controller = new AbortController();
  const options = {passive: true, signal: controller.signal};
  const reduced = host.matchMedia("(prefers-reduced-motion: reduce)");
  let seed = 3607;
  function random() {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 4294967296;
  }
  function gaussian() {
    return Math.sqrt(-2 * Math.log(1 - random())) * Math.cos(6.283 * random());
  }
  // Paint a deep, open current at three focus distances. Coordinates are in
  // scene space so the same composition can be reframed on a narrow screen.
  const sceneWidth = 1536, sceneHeight = 720;
  function spine(u) {
    return 315 - 88 * Math.exp(-(((u-.25)/.18)**2))
               + 137 * Math.exp(-(((u-.60)/.175)**2))
               - 150 * Math.exp(-(((u-.99)/.16)**2));
  }
  function makePlane(layer) {
    const tile = document.createElement("canvas");
    tile.width = sceneWidth; tile.height = sceneHeight;
    const ink = tile.getContext("2d");
    ink.globalCompositeOperation = "lighter";
    let remaining = [3800, 39000, 1800][layer];
    function paintParticle() {
      const u = random(), x = u*sceneWidth;
      const focus = Math.exp(-(((u-.62)/.19)**2));
      const gold = Math.exp(-(((u-.60)/.105)**2));
      const ribbon = Math.sin(u*12 + .8);
      const spread = layer === 1 ? (random()<.56 ? 3 : 22) : 42;
      const offset = gaussian() * spread * (1.5 - .8*focus);
      const y = spine(u) + offset + (layer-1)*(24+22*ribbon)
        + 13*Math.sin(u*17 + offset*.015)*(1-focus);
      const warm = random() < gold*(layer===1 ? .97 : .25);
      const color = warm ? (random()<.26 ? "255,227,168" : "245,145,61")
        : (random()<.16 && layer===1 ? "161,218,255" : "35,116,238");
      const radius = layer===0 ? 4+random()*10 : layer===2 ? 1+random()**3*6 : .33+random()**4*1.3;
      const alpha = (layer===0 ? .035 : layer===2 ? .32 : .65)
        * (.19+.81*Math.sin(Math.PI*u)**.7) * (.36+.64*focus);
      const blur = layer!==1 || (1-focus)*random()>.42;
      if (blur) {
        const r = radius * (layer===1 ? 2.8 : 1.5);
        const halo = ink.createRadialGradient(x,y,0,x,y,r);
        halo.addColorStop(0, "rgba("+color+","+alpha+")");
        halo.addColorStop(.45, "rgba("+color+","+(alpha*.54)+")");
        halo.addColorStop(1, "rgba("+color+",0)");
        ink.fillStyle = halo;
        ink.fillRect(x-r,y-r,2*r,2*r);
      } else {
        ink.fillStyle = "rgba("+color+","+alpha+")";
        ink.beginPath(); ink.arc(x,y,radius,0,Math.PI*2); ink.fill();
      }
    }
    return {
      tile,
      paintBatch() {
        const count = Math.min(remaining, 80);
        for (let i = 0; i < count; i++) paintParticle();
        remaining -= count;
        return remaining === 0;
      },
    };
  }
  let artwork = host.truthLensStarArtwork;
  let pendingPlanes;
  let planeIndex = 0;
  let idle = 0;
  let w = 0, h = 0, px = 0, py = 0, targetX = 0, targetY = 0;
  let elapsed = 0, previous = 0, frame = 0;
  function canDraw() {
    return canvas.isConnected && !reduced.matches && !document.hidden
      && !document.documentElement.hasAttribute("data-tl-navigating");
  }
  function cancelIdle() {
    if (!idle) return;
    if (host.cancelIdleCallback) host.cancelIdleCallback(idle);
    else host.clearTimeout(idle);
    idle = 0;
  }
  function scheduleBuild() {
    if (host.requestIdleCallback) idle = host.requestIdleCallback(buildArtwork, {timeout: 100});
    else idle = host.setTimeout(buildArtwork, 16);
  }
  function buildArtwork(deadline) {
    idle = 0;
    if (!canDraw()) return;
    if (deadline && !deadline.didTimeout && deadline.timeRemaining() < 2) {
      scheduleBuild();
      return;
    }
    pendingPlanes ??= [0, 1, 2].map(makePlane);
    const budget = deadline && !deadline.didTimeout ? Math.min(4, deadline.timeRemaining()) : 4;
    const until = host.performance.now() + budget;
    do {
      if (pendingPlanes[planeIndex].paintBatch()) planeIndex++;
    } while (planeIndex < pendingPlanes.length && host.performance.now() < until);
    if (planeIndex < pendingPlanes.length) {
      scheduleBuild();
      return;
    }
    artwork = host.truthLensStarArtwork ??= {
      planes: pendingPlanes.map(plane => plane.tile),
      sparks: Array.from({length:480}, () => ({
        phase:random(), offset:gaussian()*27, speed:.025+random()*.026, size:.6+random()*1.2
      })),
    };
    pendingPlanes = null;
    sync();
  }
  function reset() { targetX = targetY = 0; }
  function resize() {
    const r = canvas.getBoundingClientRect();
    w = r.width; h = r.height;
    const scale = Math.min(host.devicePixelRatio, 1.6);
    canvas.width = Math.round(w * scale);
    canvas.height = Math.round(h * scale);
    ctx.setTransform(scale,0,0,scale,0,0);
  }
  function draw(now) {
    if (!canDraw()) return;
    const dt = Math.min((now - (previous || now)) / 1000, .06);
    previous = now; elapsed += dt;
    const ease = 1 - Math.exp(-5 * dt);
    px += (targetX - px) * ease; py += (targetY - py) * ease;
    const linearTheme = canvas.parentElement.classList.contains("tl-backdrop--linear");
    ctx.fillStyle = linearTheme ? "#080c17" : "#02050b";
    ctx.fillRect(0,0,w,h);
    const width = linearTheme ? w*1.75 : Math.max(w*1.24, Math.min(h*1.20,w*1.82));
    const left = linearTheme ? -w*.36 : (w-width)*.55;
    const scale = linearTheme ? h/890 : Math.max(h/710, Math.min(width/sceneWidth*1.55,h/430));
    const mobile = w < 760;
    const mainArc = linearTheme
      ? u => h*((mobile ? .67 : .72)-(mobile ? .36 : .65)*((u+.025)/.84)**3.55)
      : u => h*.55+(spine(u)-320)*scale;
    function shift(u,layer) {
      const depth = .53+layer*.41;
      return depth*(py*h*.105 + px*h*.075*(2*u-1)
        + h*.032*Math.sin(6*u-elapsed*.48+layer*.3));
    }
    ctx.globalCompositeOperation = "lighter";
    function paintPlane(plane, layer, arc) {
      const depth = .53+layer*.41;
      const drift = px*width*.036*depth + Math.sin(elapsed*.12)*width*.008*depth;
      // A travelling compression carries dense patches through the bend.
      const advance = t => t + .035*Math.sin(8*t-elapsed*.62+layer*.4);
      // Clip only at the viewport. Adjacent strips share their projected edge.
      for (let sx=0;sx<sceneWidth;sx+=12) {
        const u=sx/sceneWidth, v=(sx+12)/sceneWidth;
        const start=advance(u), end=advance(v);
        const x=left+width*start+drift;
        const y=arc(start)+shift(start,layer)-spine(u)*scale;
        const nextY=arc(end)+shift(end,layer)-spine(v)*scale;
        const stripWidth=width*(end-start);
        ctx.save();
        ctx.transform(1,(nextY-y)/stripWidth,0,1,x,y);
        ctx.drawImage(plane,sx,0,12,sceneHeight,0,0,stripWidth+.18,sceneHeight*scale);
        ctx.restore();
      }
    }
    if (linearTheme) {
      const foregroundArc = u => h*(.79+.24*Math.sin(Math.PI*(u-.16)/.91));
      ctx.globalAlpha = .58;
      paintPlane(artwork.planes[1], 2, foregroundArc);
      ctx.globalAlpha = 1;
    }
    artwork.planes.forEach((plane, layer) => paintPlane(plane, layer, mainArc));
    for (const spark of artwork.sparks) {
      const u=(spark.phase+elapsed*spark.speed)%1;
      const drift=px*width*.036*.94 + Math.sin(elapsed*.12)*width*.008*.94;
      const x=left+width*u+drift;
      const y=mainArc(u)+spark.offset*scale+shift(u,1);
      const tailFraction=spark.speed*.34;
      const tail=width*tailFraction;
      const warm=Math.abs(u-.60)<.115;
      const tint=warm ? "255,191,111" : "115,194,255";
      const fade=Math.sin(Math.PI*u)**2*.8;
      const endY=y+mainArc(u-tailFraction)-mainArc(u);
      const glow=ctx.createLinearGradient(x-tail,endY,x,y);
      glow.addColorStop(0,"rgba("+tint+",0)");
      glow.addColorStop(1,"rgba("+tint+","+fade+")");
      ctx.strokeStyle=glow; ctx.lineWidth=spark.size;
      ctx.beginPath(); ctx.moveTo(x-tail,endY); ctx.lineTo(x,y); ctx.stroke();
      ctx.fillStyle="rgba("+tint+","+fade+")";
      ctx.beginPath(); ctx.arc(x,y,spark.size*.78,0,2*Math.PI); ctx.fill();
    }
    ctx.globalCompositeOperation = "source-over";
    if (!canvas.hasAttribute("data-painted")) canvas.setAttribute("data-painted", "");
    frame = host.requestAnimationFrame(draw);
  }
  function sync() {
    host.cancelAnimationFrame(frame); cancelIdle(); previous = 0;
    if (!canDraw()) return;
    if (artwork) {
      resize();
      frame = host.requestAnimationFrame(draw);
    } else {
      scheduleBuild();
    }
  }
  function dispose() {
    host.cancelAnimationFrame(frame); cancelIdle(); controller.abort(); delete canvas.dataset.active;
  }
  host.addEventListener("pointermove", e => {
    if (w && h) { targetX = 2*e.clientX/w-1; targetY = 2*e.clientY/h-1; }
  }, options);
  host.addEventListener("pointerout", e => { if (!e.relatedTarget) reset(); }, options);
  host.addEventListener("pointerup", e => { if (e.pointerType !== "mouse") reset(); }, options);
  host.addEventListener("pointercancel", reset, options);
  host.addEventListener("blur", reset, options);
  host.addEventListener("resize", resize, options);
  reduced.addEventListener("change", sync, options);
  document.addEventListener("visibilitychange", sync, options);
  document.addEventListener("truthlens:navigation", sync, options);
  sync();
  return dispose;
}
