#!/bin/sh
# 上游：github.com/IntelligentElectron/universal-netlist 2.0.2（npm sha512-OrDrhiWJxNVC9FCaL+XMm4sg0zG5If6gVaekxpT3RuArbJJiLjOq3kI3zJGMLOBkfNWdXsR7pMElOV4E6NMa/g==）
# 重新生成 universal-netlist.mjs（单文件，离线可用）。在空目录里运行：
#   npm init -y && npm i --ignore-scripts --save-exact @intelligentelectron/universal-netlist@2.0.2 esbuild && node node_modules/esbuild/install.js && sh build.sh
# 不含 render_page 需要的字体和 wasm：看图用 PDF。
P=node_modules/@intelligentelectron/universal-netlist
node_modules/.bin/esbuild $P/dist/index.js --bundle --platform=node --format=esm --target=node22 --minify-whitespace --minify-syntax \
 '--external:*.wasm' '--external:*.ttf' --legal-comments=eof --outfile=universal-netlist.mjs --metafile=meta.json \
 '--banner:js=import{createRequire as __cr}from"node:module";const require=__cr(import.meta.url);' --log-level=error
