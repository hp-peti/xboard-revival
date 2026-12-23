"""Browser end-to-end test of the web app against its built-in simulated Xboard.

    python3 web/serve.py 8061 --no-browser &
    pip install playwright && playwright install chromium     # once
    python3 tests/web_e2e.py [--chrome /path/to/chrome] [--shots DIR]
"""
import argparse
import asyncio
import os
from playwright.async_api import async_playwright
ap = argparse.ArgumentParser()
ap.add_argument('--chrome', default=None)
ap.add_argument('--url', default='http://localhost:8061/?demo')
ap.add_argument('--shots', default=None)
ARGS = ap.parse_args()


def shot(name):
    return os.path.join(ARGS.shots, 'web-%s.png' % name) if ARGS.shots else None


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path=ARGS.chrome, args=['--no-sandbox'])
        pg = await b.new_page(viewport={'width': 1400, 'height': 950})
        errors = []
        pg.on('pageerror', lambda e: errors.append(str(e)))
        pg.on('console', lambda m: errors.append('console:' + m.text) if m.type == 'error' else None)
        await pg.goto(ARGS.url)
        await pg.wait_for_function("document.querySelector('#status').textContent.startsWith('Read bank')", timeout=10000)
        print('status:', await pg.text_content('#status'))
        if ARGS.shots:
            await pg.screenshot(path=shot('controls'))
        # interact: change knob 1 mode to NRPN, cc, name; store; select patch 5
        card = pg.locator('.card').nth(0)
        await card.locator('select').first.select_option('10')
        await pg.wait_for_timeout(200)
        assert await pg.evaluate("window.xboard.sim.activePatch.controllers[0].mode") == 10
        await card.locator('input').first.fill('Cutoff')
        await card.locator('input').first.dispatch_event('change')
        await pg.click('#store')
        await pg.wait_for_timeout(300)
        assert await pg.evaluate("window.xboard.sim.patches[0].controllers[0].label") == 'Cutoff'
        await pg.click('#patches li[data-n="5"]')
        await pg.wait_for_timeout(300)
        assert await pg.evaluate("window.xboard.sim.bank.currentPatch") == 5 and await pg.text_content('#lcd') == '05'
        for tab in ['keyboard', 'program', 'zones', 'monitor']:
            await pg.click(f'#tabs button[data-tab="{tab}"]')
            if tab == 'keyboard':
                await pg.click('#curves canvas[data-curve="2"]')
            if tab == 'zones':
                await pg.locator('#zones-global input[type=checkbox]').check()
            if tab == 'monitor':
                await pg.select_option('#sim-ctrl', '16')
                await pg.fill('#sim-slider', '90')
                await pg.dispatch_event('#sim-slider', 'input')
            await pg.wait_for_timeout(300)
            if ARGS.shots:
                await pg.screenshot(path=shot(tab))
        assert await pg.evaluate("window.xboard.sim.activePatch.velocityCurve") == 2
        assert await pg.evaluate("window.xboard.sim.activeZones.zonesEnable") == 1
        assert 'Mod Wheel = 90' in await pg.text_content('#monitor')
        assert not errors, errors
        print('web e2e OK')
        await b.close()
asyncio.run(main())
