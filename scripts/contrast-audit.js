// Evaluate this function in the browser. Walks both the shell and open components.
() => {
  const parse = value => {
    const parts = value.match(/[\d.]+/g)?.map(Number);
    return parts?.length >= 3 ? [...parts.slice(0, 3), parts[3] ?? 1] : [0, 0, 0, 0];
  };
  const blend = (front, back) => front.slice(0,3).map((v,i)=>v*front[3]+back[i]*(1-front[3]));
  const parent = element => element.parentElement || element.getRootNode().host;
  const luminance = rgb => rgb.map(v=>v/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4).reduce((sum,v,i)=>sum+v*[.2126,.7152,.0722][i],0);
  const ratio = (a,b) => {const x=luminance(a),y=luminance(b);return (Math.max(x,y)+.05)/(Math.min(x,y)+.05);};
  const violations = [], unknown = [];
  let checked = 0;
  function inspect(root) {
    for (const element of root.querySelectorAll('*')) {
      if(element.shadowRoot) inspect(element.shadowRoot);
      const style=getComputedStyle(element);
      if(!element.getClientRects().length || style.visibility!=='visible' || ['SCRIPT','STYLE','SVG','PATH'].includes(element.tagName))continue;
      const text=[...element.childNodes].filter(n=>n.nodeType===Node.TEXT_NODE).map(n=>n.textContent.trim()).join(' ').trim();
      const placeholder=element.matches('input[placeholder],textarea[placeholder]') && !element.value;
      const fieldValue=element.matches('input:not([type=hidden],[type=checkbox],[type=radio],[type=file],[type=range]),textarea,select') && Boolean(element.value);
      if(!text && !placeholder && !fieldValue)continue;
      const chain=[];for(let p=element;p;p=parent(p))chain.unshift(p);
      let background=[255,255,255],opacity=1;
      for(const p of chain){const s=getComputedStyle(p);opacity*=Number(s.opacity);const color=parse(s.backgroundColor);color[3]*=opacity;background=blend(color,background);}
      if(opacity<.01)continue;
      const test=(label,color,extraOpacity=1)=>{
        const foreground=parse(color);foreground[3]*=opacity*extraOpacity;
        const score=ratio(blend(foreground,background),background);checked++;
        if(score<4.5)violations.push({text:label.slice(0,100),selector:element.id?'#'+element.id:element.tagName.toLowerCase()+'.'+[...element.classList].join('.'),ratio:Number(score.toFixed(2)),color,background:background.map(Math.round),opacity:Number(opacity.toFixed(2))});
      };
      if(text)test(text,element.ownerSVGElement && element.tagName.toLowerCase()==='text'?style.fill:style.color);
      if(fieldValue)test('Field value: '+(element.id || element.tagName.toLowerCase()),style.color);
      if(placeholder){const p=getComputedStyle(element,'::placeholder');test('Placeholder: '+element.getAttribute('placeholder'),p.color,Number(p.opacity));}
    }
  }
  inspect(document);
  return {checked,violations:violations.sort((a,b)=>a.ratio-b.ratio),unknown};
}
