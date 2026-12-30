// Validate syntax before scanning for duplicate decoded keys. Otherwise
// an unterminated string can force a new scan from every escaped quote.
export function parsePortable(text,limit=500000) {
  if(typeof text!=='string'||!text.length||text.length>limit)throw Error('Choose a smaller JSON export.');
  let value;
  try{value=JSON.parse(text);}catch{throw Error('Expected a valid JSON export.');}
  const stack=[];
  for(const [tok] of text.matchAll(/"(?:[^"\\]|\\.)*"(?:\s*:)?|[{}[\]]|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g)){
    if(tok==='{'||tok==='['){
      if(stack.length>=16)throw Error('The export has too many nested fields.');
      stack.push(tok==='{'?new Set():null);
    }else if(tok==='}'||tok===']')stack.pop();
    else if(tok.startsWith('"')){
      if(tok.endsWith(':')){
        const names=stack.at(-1);
        let key;
        try {key=JSON.parse(tok.slice(0,-1));}catch{throw Error('Invalid field name.');}
        if(!names||names.has(key)||['__proto__','prototype','constructor'].includes(key))
          throw Error('Duplicate or unsupported field in the export.');
        names.add(key);
      }
    }else if(!/^\d{1,16}$/.test(tok)||!Number.isSafeInteger(Number(tok)))
      throw Error('Use integer timestamps and quoted decimal amounts.');
  }
  return value;
}

export function shape(obj,required,optional=[]){
  if(!obj||typeof obj!=='object'||Array.isArray(obj)||
    !required.every(k=>Object.hasOwn(obj,k))||
    !Object.keys(obj).every(k=>required.includes(k)||optional.includes(k)))
    throw Error('Missing or unexpected fields in the export.');
}

export function integer(n,max=Number.MAX_SAFE_INTEGER){
  if(!Number.isSafeInteger(n)||n<0||n>max)throw Error('Invalid integer or clock.');
  return n;
}

export function decimalField(s,max=1e12){
  if(typeof s!=='string'||!/^(?:0|[1-9]\d{0,12})(?:\.\d{1,12})?$/.test(s)||Number(s)>max||
    (Number(s)===max&&s.includes('.')&&Number.isInteger(max)&&/[1-9]/.test(s.split('.')[1])))
    throw Error('Invalid decimal amount. Use up to 12 places.');
  return s;
}
