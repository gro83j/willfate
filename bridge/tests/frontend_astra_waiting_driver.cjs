// Offline CSS/DOM fixture, invoked only by the coordinating agent's pytest run.
const fs = require('node:fs');
const path = require('node:path');
const { createRequire } = require('node:module');

async function main() {
  const input = JSON.parse(fs.readFileSync(0, 'utf8'));
  const cliPackage = path.join(process.env.APPDATA, 'npm', 'node_modules', '@playwright', 'cli', 'package.json');
  const { chromium } = createRequire(cliPackage)('playwright');
  // A fresh, headless Chrome context; never attach to a logged-in browser.
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    const page = await browser.newPage({
      viewport: { width: input.width, height: input.height }, reducedMotion: input.motion,
    });
    await page.route('**/*', route => route.abort());
    await page.setContent(`<style>${input.style}</style><div class="message-list" style="height:calc(100dvh - 240px)" id="messageList"></div>`);
    await page.addScriptTag({ content: input.functions });
    await page.evaluate(() => {
      const hex = { index: 1, name: '乾为天', symbol: '䷀', line: '九三',
        text: '君子终日乾乾，夕惕若厉，无咎。'.repeat(3) };
      document.querySelector('#messageList').innerHTML = `
        <article class="message user"><div class="bubble"><p>${'长用户资料与问题。'.repeat(100)}${'unbroken'.repeat(60)}</p></div><div class="avatar">你</div></article>
        <section class="thinking-layer"><div class="thinking-core">
          <div class="thinking-stack">${renderHexCard(hex, 0)}${renderHexCard(hex, 1, 'is-idle')}</div>
          <div class="thinking-progress-copy"><p>正在生成回答，任务仍在后台继续。</p></div>
        </div></section>`;
    });
    // Sample real motion after message entry and halfway through the 700ms swap.
    await page.waitForTimeout(450);
    const samples = [];
    for (const phase of ['live', 'transition', 'settled']) {
      await page.evaluate(phase => {
        const cards = document.querySelectorAll('.hex-card');
        if (phase === 'transition') {
          updateHexCard(cards[1], { index: 2, name: '坤为地', line: '六二', text: '直方大，不习无不利。'.repeat(6) });
          cards[0].className = 'hex-card is-exiting';
          cards[1].className = 'hex-card is-entering';
        } else if (phase === 'settled') {
          cards[0].className = 'hex-card is-idle';
          cards[1].className = 'hex-card is-live';
        }
      }, phase);
      await page.waitForTimeout(phase === 'transition' ? 350 : 30);
      const boxes = await page.evaluate(() => {
        const elementRect = element => {
          const r = element.getBoundingClientRect();
          return { top: r.top, bottom: r.bottom, left: r.left, right: r.right };
        };
        const rect = selector => {
          return elementRect(document.querySelector(selector));
        };
        const list = document.querySelector('#messageList');
        const stack = document.querySelector('.thinking-stack');
        // Include BOTH painted transition slots, not just the incoming/live card.
        // Reduced motion hides the exiting slot through computed opacity.
        // Use transformed bounds without clipping them to the wait container:
        // clipping here would conceal the very overflow regression we must catch.
        const visibleCards = Array.from(stack.querySelectorAll('.hex-card'))
          .filter(card => {
            const style = getComputedStyle(card);
            return style.display !== 'none' && style.visibility !== 'hidden'
              && style.visibility !== 'collapse' && Number(style.opacity) > 0;
          })
          .map(card => ({
            slot: card.dataset.hexSlot, phase: card.className,
            card: elementRect(card), icon: elementRect(card.querySelector('.hex-icon')),
            symbol: elementRect(card.querySelector('.hex-symbol')),
            label: elementRect(card.querySelector('.thinking-label')),
          }));
        return {
          visibleCards,
          message: rect('.message.user'), bubble: rect('.bubble'),
          wait: rect('.thinking-layer'), stack: rect('.thinking-stack'),
          label: rect('.hex-card.is-entering .thinking-label, .hex-card.is-live .thinking-label'),
          progress: rect('.thinking-progress-copy'),
          horizontalOverflow: list.scrollWidth > list.clientWidth + 1,
          stackClips: stack.scrollHeight > stack.clientHeight + 1,
        };
      });
      samples.push({ phase, boxes });
    }
    process.stdout.write(JSON.stringify(samples));
  } finally {
    await browser.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
