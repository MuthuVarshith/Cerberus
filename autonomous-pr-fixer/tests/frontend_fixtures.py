"""Small front-end projects with one bug each: a page (HTML and CSS), a React component, and an Angular component."""
from __future__ import annotations

import json
from typing import Any, Dict

from tests.language_checks import Project


def _json(data: Dict[str, Any]) -> str:
    return json.dumps(data, indent=2) + "\n"


PAGE = Project(
    title="The page scrolls sideways on a phone",
    body="On a screen 375 pixels wide the card in style.css is wider than the screen.",
    files={
        "package.json": _json({"name": "page", "private": True, "scripts": {"test": "playwright test"},
                               "devDependencies": {"@playwright/test": "^1.66.0"}}),
        "playwright.config.js": """import { defineConfig, devices } from '@playwright/test';

export default defineConfig({
  testDir: './tests',
  use: { baseURL: 'http://127.0.0.1:4173' },
  webServer: { command: 'node server.mjs', url: 'http://127.0.0.1:4173' },
  projects: [
    { name: 'chromium', use: { ...devices['Desktop Chrome'] } },
    { name: 'firefox', use: { ...devices['Desktop Firefox'] } },
  ],
});
""",
        "server.mjs": """import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';

const types = { '/': 'text/html', '/style.css': 'text/css' };
createServer(async (request, response) => {
  const type = types[request.url];
  response.writeHead(type ? 200 : 404, { 'content-type': type ?? 'text/plain' });
  response.end(type ? await readFile(request.url === '/' ? 'index.html' : 'style.css') : '');
}).listen(4173, '127.0.0.1');
""",
        "index.html": """<!doctype html>
<html lang="en">
  <head>
    <meta name="viewport" content="width=device-width">
    <title>Shop</title>
    <link rel="stylesheet" href="/style.css">
  </head>
  <body>
    <div class="card" id="offer">
      <h1>Teapot</h1>
      <p class="price">12 euros</p>
    </div>
  </body>
</html>
""",
        "style.css": """body {
  margin: 0;
}

.card {
  border: 1px solid;
  width: 600px;
  box-sizing: border-box;
}
""",
        "tests/page.spec.js": """import { test, expect } from '@playwright/test';

test.describe('shop', () => {
  test('shows the price', async ({ page }) => {
    await page.goto('/');
    await expect(page.locator('.price')).toBeVisible({ timeout: 2000 });
  });
});
""",
    },
    source="style.css",
    test_path="tests/page.spec.js",
    linked_from="index.html",  # the browser test opens an address, and only the server knows which file answers it
    reproduction="""import { test, expect } from '@playwright/test';

test('fits a phone', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 700 });
  await page.goto('/');
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
});
""",
    reproduction_name="phone.spec.js",
    symbol=".card",
    buggy="  width: 600px;\n",
    fixed="  max-width: 600px;\n",
    wrong="  width: 500px;\n",
    breaks="  display: none;\n",
    extra_files={"print.css": ".card { border: 0; }\n"},
)

REACT = Project(
    title="The cart ignores how many of an item were ordered",
    body="`Cart` shows 12 euros for two teapots at 12 euros each. It should show 24.",
    files={
        "package.json": _json({"name": "cart", "private": True, "type": "module", "scripts": {"test": "vitest run"},
                               "dependencies": {"react": "^19.0.0", "react-dom": "^19.0.0"},
                               "devDependencies": {"@testing-library/react": "^16.0.0", "@testing-library/dom": "^10.0.0",
                                                   "@vitejs/plugin-react": "^6.0.0", "jsdom": "^31.0.0", "vitest": "^5.0.0"}}),
        "vite.config.js": """import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

export default defineConfig({ plugins: [react()], test: { environment: 'jsdom', globals: true } });
""",
        "src/Cart.jsx": """export function Cart({ items }) {
  const total = items.reduce(
    (sum, item) =>
      sum + item.price,
    0,
  );
  return items.length ? <p role="status">Total: {total} euros</p> : <p>Your cart is empty</p>;
}
""",
        "src/Cart.test.jsx": """import { render, screen } from '@testing-library/react';
import { Cart } from './Cart';

describe('Cart', () => {
  it('says when it is empty', () => {
    render(<Cart items={[]} />);
    expect(screen.getByText('Your cart is empty')).toBeTruthy();
  });

  it('adds up the prices', () => {
    render(<Cart items={[{ price: 3, count: 1 }, { price: 4, count: 1 }]} />);
    expect(screen.getByRole('status').textContent).toBe('Total: 7 euros');
  });
});
""",
    },
    source="src/Cart.jsx",
    test_path="src/Cart.test.jsx",
    reproduction="""import { render, screen } from '@testing-library/react';
import { Cart } from './Cart';

it('counts every item', () => {
  render(<Cart items={[{ price: 12, count: 2 }]} />);
  expect(screen.getByRole('status').textContent).toBe('Total: 24 euros');
});
""",
    reproduction_name="count.test.jsx",
    symbol="Cart",
    buggy="      sum + item.price,\n",
    fixed="      sum + item.price * item.count,\n",
    wrong="      sum + item.count,\n",
    breaks="      sum + 24,\n",
)


def angular(major: int) -> Project:
    """Angular 21 and later test with Vitest and need no browser; before that, `ng test` starts Karma."""
    karma = major < 21
    core = f"^{major}.0.0"
    test: Dict[str, Any] = {"builder": "@angular/build:unit-test"}
    dev = {"@angular/build": core, "@angular/cli": core, "@angular/compiler-cli": core}
    if karma:
        test = {"builder": "@angular/build:karma", "options": {"polyfills": ["zone.js", "zone.js/testing"], "tsConfig": "tsconfig.spec.json"}}
        dev.update({"@types/jasmine": "~5.1.0", "jasmine-core": "~5.9.0", "karma": "~6.4.0", "karma-chrome-launcher": "~3.2.0",
                    "karma-coverage": "~2.2.0", "karma-jasmine": "~5.1.0", "karma-jasmine-html-reporter": "~2.1.0", "typescript": "~5.9.2"})
    else:
        dev.update({"jsdom": "^31.0.0", "typescript": "~6.0.2", "vitest": "^5.0.0"})
    build = {"builder": "@angular/build:application", "options": {"browser": "src/main.ts", "tsConfig": "tsconfig.app.json"},
             "configurations": {"development": {"optimization": False, "sourceMap": True}}, "defaultConfiguration": "development"}
    dependencies = {f"@angular/{name}": core for name in ("common", "compiler", "core", "platform-browser")}
    dependencies.update({"rxjs": "~7.8.0", "tslib": "^2.3.0", **({"zone.js": "~0.15.0"} if karma else {})})
    head = """import { TestBed } from '@angular/core/testing';
import { Cart } from './cart';

"""
    return Project(
        title="The cart ignores how many of an item were ordered",
        body="The template cart.html shows 12 euros for two teapots at 12 euros each. It should show 24.",
        files={
            "package.json": _json({"name": "cart", "private": True, "scripts": {"test": "ng test"}, "dependencies": dependencies, "devDependencies": dev}),
            "angular.json": _json({"version": 1, "projects": {"cart": {"projectType": "application", "root": "", "sourceRoot": "src",
                                                                       "architect": {"build": build, "test": test}}}}),
            "tsconfig.json": _json({"compilerOptions": {"strict": True, "skipLibCheck": True, "experimentalDecorators": True, "importHelpers": True,
                                                        "target": "ES2022", "module": "preserve"}, "files": []}),
            "tsconfig.app.json": _json({"extends": "./tsconfig.json", "compilerOptions": {"types": []}, "include": ["src/**/*.ts"],
                                        "exclude": ["src/**/*.spec.ts"]}),
            "tsconfig.spec.json": _json({"extends": "./tsconfig.json", "compilerOptions": {"types": ["jasmine" if karma else "vitest/globals"]},
                                         "include": ["src/**/*.spec.ts"]}),
            ".gitignore": "node_modules/\n.angular/\ndist/\n",
            "src/index.html": "<!doctype html>\n<html>\n  <body><app-cart></app-cart></body>\n</html>\n",
            "src/main.ts": "import { bootstrapApplication } from '@angular/platform-browser';\nimport { Cart } from './app/cart';\n\nbootstrapApplication(Cart);\n",
            "src/app/cart.ts": """import { Component, input } from '@angular/core';

@Component({ selector: 'app-cart', templateUrl: './cart.html' })
export class Cart {
  readonly name = input('Teapot');
  readonly price = input(12);
  readonly count = input(1);
}
""",
            "src/app/cart.html": """<h1>{{ name() }}</h1>
<p id="total">
  Total: {{ price() }} euros
</p>
""",
            "src/app/cart.spec.ts": head + """describe('Cart', () => {
  it('shows the name and the price', async () => {
    const fixture = TestBed.createComponent(Cart);
    await fixture.whenStable();
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('h1').textContent).toBe('Teapot');
    expect(fixture.nativeElement.querySelector('#total').textContent).toContain('12 euros');
  });
});
""",
        },
        source="src/app/cart.html",
        test_path="src/app/cart.spec.ts",
        reproduction=head + """it('counts every item', async () => {
  const fixture = TestBed.createComponent(Cart);
  fixture.componentRef.setInput('count', 2);
  await fixture.whenStable();
  fixture.detectChanges();
  expect(fixture.nativeElement.querySelector('#total').textContent).toContain('24 euros');
});
""",
        reproduction_name="count.spec.ts",
        symbol="cart.html",
        buggy="  Total: {{ price() }} euros\n",
        fixed="  Total: {{ price() * count() }} euros\n",
        wrong="  Total: {{ count() }} euros\n",
        breaks="  Total: 24 euros\n",
    )
