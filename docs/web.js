"use strict";
// Stands in for the Android app's native side when the screens run in a browser.
window.Native={
  get(id,url,ms){
    const stop=new AbortController(),t=setTimeout(()=>stop.abort(),ms+5000);
    fetch(url,{cache:"no-store",signal:stop.signal})
      .then(r=>{if(!r.ok)throw new Error("Server answered HTTP "+r.status);return r.text()})
      .then(b=>window.__reply(id,b,null),e=>window.__reply(id,null,e.message||"Network error"))
      .finally(()=>clearTimeout(t));
  },
  openTwitch(){window.open("https://www.twitch.tv/merc_uk","_blank","noopener")}
};
document.addEventListener("visibilitychange",()=>document.hidden?window.__pause():window.__resume());
if("serviceWorker" in navigator)navigator.serviceWorker.register("sw.js").catch(()=>{});
// iPhone has no install prompt, so show how to add it, until dismissed or installed.
addEventListener("DOMContentLoaded",()=>{
  const ios=/iPhone|iPad|iPod/.test(navigator.userAgent)||(navigator.platform==="MacIntel"&&navigator.maxTouchPoints>1);
  let seen=false;try{seen=localStorage.getItem("tip")==="1"}catch(e){}
  if(!ios||navigator.standalone||seen)return;
  const d=document.createElement("div");
  d.style.cssText="margin:12px auto 0;width:calc(100% - 32px);max-width:608px;border:1px solid var(--gold);border-radius:12px;padding:12px 14px;display:flex;gap:12px;align-items:center;background:var(--pan);font-size:14px";
  d.innerHTML='<div class="g"><b>Get it as an app</b><br><span class="mut">In Safari, tap Share, then Add to Home Screen.</span></div><button style="min-height:44px;padding:0 6px;color:var(--gold);font-weight:700">Got it</button>';
  d.querySelector("button").onclick=()=>{d.remove();try{localStorage.setItem("tip","1")}catch(e){}};
  document.querySelector("main").before(d);
});
