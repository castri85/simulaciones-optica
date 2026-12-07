'use strict';
const fs=require('node:fs'), path=require('node:path');
let page=fs.readFileSync(path.join(__dirname,'index.html'),'utf8');
page=page.replace(/<link rel="stylesheet" href="styles\.css(?:\?[^"]*)?">/,()=>'<style>'+fs.readFileSync(path.join(__dirname,'styles.css'),'utf8')+'</style>');
for(const name of ['model.js','app.js']) page=page.replace(new RegExp('<script src="'+name.replace('.', '\\.')+'(?:\\?[^"]*)?" defer></script>'),'');
page=page.replace('</body>',()=>['model.js','app.js'].map(name=>'<script>'+fs.readFileSync(path.join(__dirname,name),'utf8')+'</script>').join('\n')+'\n</body>');
fs.writeFileSync(path.join(__dirname,'Z-scan.html'),page);
console.log('Built Z-scan.html (offline, self-contained).');
