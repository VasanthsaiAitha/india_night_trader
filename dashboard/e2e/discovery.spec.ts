import { test, expect } from '@playwright/test';

test('automatic selection saves a paper rule without typing a symbol', async ({page})=>{
  let saved = false;
  await page.route('**/api/dashboard/paper', async route=>{
    if(route.request().method()==='POST'){
      const data=route.request().postDataJSON();
      saved=data.mode==='paper' && data.data_label==='external' && data.rules.DEMO.buy_limit===20;
    }
    await route.fulfill({json:{config:null}});
  });
  await page.route('**/api/dashboard/discovery',route=>route.fulfill({json:{
    rows:100,discovered:80,scanned:10,rejected:9,health:{},reasons:{stale:9},
    candidates:[{symbol:'DEMO',at:new Date().toISOString(),score:5,volume:100000,costs:'0.01',
      rule:{buy_limit:20,stop:19,target:22}}]
  }}));
  await page.goto('/');
  await page.getByRole('button',{name:'Paper Session Setup'}).click();
  await page.getByLabel('Stock selection').selectOption('automatic');
  await expect(page.getByText(/80 discovered/)).toBeVisible();
  await page.getByRole('button',{name:'Save paper session'}).click();
  await expect.poll(()=>saved).toBe(true);
});
