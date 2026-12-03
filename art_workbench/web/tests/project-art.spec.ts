import { expect, test } from '@playwright/test';
import { execFile } from 'node:child_process';
import { join } from 'node:path';
import { promisify } from 'node:util';
import { localServer, python, repo } from './helpers';

test('classifies eight walking frames, keeps old links, and binds notes to one version', async ({ page }, testInfo) => {
  const input = testInfo.outputPath('森林角色素材');
  await promisify(execFile)(python, ['-X', 'utf8', '-c', `from pathlib import Path
from PIL import Image, ImageDraw
import sys
root = Path(sys.argv[1]); root.mkdir(parents=True)
for index in range(8):
    im = Image.new('RGBA', (40, 40)); ImageDraw.Draw(im).ellipse((5+index, 6, 25+index, 33), fill='#639A77')
    im.save(root / f'行走{index+1:02}.png')
for name, color in [('设定图','#714C83'), ('烟尘','#9F8260')]:
    Image.new('RGBA', (40,40), color).save(root / (name + '.png'))`, input], { cwd: repo });
  const service = await localServer();
  try {
    await page.goto(service.url);
    await page.getByLabel('项目名称').fill('森林关卡');
    await page.getByRole('button',{name:'创建项目'}).click();
    await page.getByRole('textbox',{name:'角色名称'}).fill('苔铃');
    await page.getByRole('button',{name:'添加角色'}).click();
    await expect(page.getByRole('link',{name:/苔铃/})).toBeVisible();
    await page.getByRole('button',{name:'添加待做素材'}).click();
    await page.getByRole('textbox',{name:'素材名称'}).fill('苔铃 · 行走');
    await page.getByRole('button',{name:'保存',exact:true}).click();
    await expect(page.getByText('苔铃 · 行走',{exact:true})).toBeVisible();
    await page.getByRole('navigation',{name:'工作区'}).getByRole('link',{name:'作品'}).click();
    await page.getByRole('button',{name:'导入素材',exact:true}).click();
    const dialog = page.getByRole('dialog',{name:'导入素材'});
    await dialog.getByLabel('选择本地素材文件夹').setInputFiles(input);
    await expect(dialog.getByRole('checkbox',{name:'全选'})).toBeVisible();
    await dialog.getByRole('checkbox',{name:'全选'}).check();
    await dialog.getByRole('checkbox',{name:'选择 烟尘.png'}).uncheck();
    await dialog.getByLabel('所属角色').selectOption({label:'苔铃'});
    await dialog.getByRole('button',{name:/分类应用到 9/}).click();
    await dialog.getByRole('checkbox',{name:'选择 设定图.png'}).uncheck();
    await dialog.getByRole('button',{name:'把所选图片组成序列'}).click();
    await dialog.getByLabel('序列作品名称').fill('苔铃 · 行走');
    const first = (await dialog.locator('.sequence-intake li').first().innerText()).split('\n')[0];
    await dialog.locator('.sequence-intake li').nth(1).getByRole('button',{name:/上移/}).click();
    expect((await dialog.locator('.sequence-intake li').first().innerText()).split('\n')[0]).not.toBe(first);
    await dialog.getByRole('button',{name:/^设定图\.png/}).click();
    await dialog.getByRole('combobox',{name:'类别',exact:true}).selectOption('design');
    await dialog.getByRole('button',{name:/^烟尘\.png/}).click();
    await dialog.getByLabel('所属角色').selectOption('');
    await dialog.getByRole('combobox',{name:'类别',exact:true}).selectOption('effect');
    await dialog.getByRole('button',{name:'确认导入'}).click();
    await expect(dialog.getByRole('status')).toHaveText('已导入 3 件作品或候选');
    await dialog.getByRole('button',{name:'回到作品库'}).click();
    await page.getByLabel('按角色筛选作品').selectOption({label:'苔铃'});
    await expect(page.getByRole('row',{name:/苔铃 · 行走/})).toBeVisible();
    await expect(page.getByRole('row',{name:/烟尘/})).toHaveCount(0);
    await page.getByLabel('按角色筛选作品').selectOption('');
    await page.getByLabel('按类别筛选作品').selectOption('effect');
    await expect(page.getByRole('row',{name:/烟尘/})).toBeVisible();
    await page.getByLabel('按类别筛选作品').selectOption('');
    await page.getByRole('row',{name:/设定图/}).dblclick();
    const parsed = new URLSearchParams(new URL(page.url()).hash.slice(1));
    const project = parsed.get('project')!;
    const version = parsed.get('version')!;
    parsed.set('view','review');
    await page.goto(`${service.url}/#${parsed}`);
    await page.getByRole('button',{name:'采用当前版本',exact:true}).click();
    await page.getByText('版本批注',{exact:true}).click();
    await page.getByLabel('批注内容').fill('保留披风轮廓');
    await page.getByRole('button',{name:'保存批注'}).click();
    await expect(page.getByText('已保存批注',{exact:true})).toBeVisible();
    await page.getByRole('link',{name:'返回作品'}).click();
    await page.getByRole('button',{name:'导入素材',exact:true}).click();
    await dialog.getByLabel('选择本地素材文件',{exact:true}).setInputFiles(join(input,'设定图.png'));
    await dialog.getByLabel('归入作品').selectOption({label:'设定图.png · 新候选'});
    await dialog.getByRole('button',{name:'确认导入'}).click();
    await expect(dialog.getByRole('status')).toHaveText('已导入 1 件作品或候选');
    await dialog.getByRole('button',{name:'回到作品库'}).click();
    const snapshot = await page.request.get(`${service.url}/api/v2/projects/${project}/workbench`).then(r=>r.json());
    const design = snapshot.assets.find((asset: {name:string}) => asset.name === '设定图.png');
    expect(design.versions).toHaveLength(2);
    expect(design.adoption.version_id).toBe(version);
    expect(design.versions[1].parent_id).toBe(version);
    const candidate = await page.request.get(`${service.url}/api/v2/versions/${design.versions[1].id}/annotations`).then(r=>r.json());
    expect(candidate.annotations).toHaveLength(0);
    const saved = await page.request.get(`${service.url}/api/v2/versions/${version}/annotations`).then(r=>r.json());
    expect(saved.annotations[0].note).toBe('保留披风轮廓');
    await page.goto(`${service.url}/#view=pipeline&project=${project}`);
    await expect(page.getByRole('heading',{name:'美术管线'})).toBeVisible();
    await expect(page.locator('.method-row').first()).toBeVisible();
    await page.screenshot({path:testInfo.outputPath('pipeline-desktop.png')});
    await page.setViewportSize({width:390,height:844});
    expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBe(390);
  } finally { await service.stop(); }
});
