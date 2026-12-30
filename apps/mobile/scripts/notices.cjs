// Build redistribution notices from the modules Metro actually emitted.
// Never copy the source map, module tree or build paths to the desktop app.
const assert = require('node:assert/strict');
const {createHash} = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const cwd = path.resolve(__dirname, '..');
const dist = path.join(cwd,'dist');
const web = path.join(dist,'_expo','static','js','web');
const read = file => fs.readFileSync(file,'utf8');

function modules(map) {
  if (map.sources) return map.sources;
  return map.sections.flatMap(({map:part})=>modules(part));
}

function generate() {
  const files=fs.readdirSync(web).filter(name=>/^index-[a-f0-9]{32}\.js$/.test(name));
  assert.equal(files.length,1,'Export one web entry first');
  const script=path.join(web,files[0]);
  const map=JSON.parse(read(script+'.map'));
  const body=fs.readFileSync(script);
  assert(map.debugId && body.includes('//# debugId='+map.debugId),'Export and source map differ');
  const digest=createHash('sha256').update(body).digest('hex');
  const lock=JSON.parse(read(path.join(cwd,'package-lock.json'))).packages;
  const used=new Set();
  for (const source of modules(map)) {
    const name=source.replaceAll('\\','/');
    if (/^(__prelude__$|\0polyfill:|\/(src\/|assets\/|App\.tsx$|index\.ts$))/.test(name))continue;
    const key=name.match(/^\/(.*node_modules\/(?:@[^/]+\/)?[^/]+)\//)?.[1];
    assert(key && /^node_modules\//.test(key) && !key.includes('..') && Object.hasOwn(lock,key),
      'Unknown package in the web export');
    used.add(key);
  }
  assert(used.has('node_modules/react') && used.has('node_modules/expo'));
  const lines=['Polywitness web client','Script SHA-256 '+digest,''];
  for (const key of [...used].sort()) {
    const dir=path.join(cwd,key);
    const pkg=JSON.parse(read(path.join(dir,'package.json')));
    const locked=lock[key];
    assert.equal(locked.version,pkg.version);
    assert.equal(key.split('node_modules/').pop(),pkg.name);
    const licenses=fs.readdirSync(dir).filter(s=>/^(licen[cs]e|notice|copying)([-.].*)?$/i.test(s))
      .sort().map(s=>read(path.join(dir,s)).trim());
    // Both packages reference the React Native repository's root MIT license.
    if(!licenses.length && ['@react-native/normalize-colors','@react-native/js-polyfills'].includes(pkg.name)) {
      const fallback=read(path.join(cwd,'node_modules','react-native','LICENSE'));
      assert(pkg.license==='MIT' && fallback.includes('Meta Platforms'));
      licenses.push(fallback.trim());
    }
    assert(licenses.length && licenses.every(s=>s.length>50),'Missing license for '+pkg.name);
    lines.push('='.repeat(72),pkg.name+' '+pkg.version+' ('+pkg.license+')','',...licenses,'');
  }
  fs.writeFileSync(path.join(dist,'THIRD-PARTY-NOTICES.txt'),lines.join('\n'));
  console.log('Wrote notices for '+used.size+' packages. Web SHA-256 '+digest);
}
generate();
