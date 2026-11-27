async (page) => {
  const tab = await page.context().newPage();
  const errors = [], submissions = [];
  tab.on('pageerror', e => errors.push(e.message));
  try {
    await tab.route('**/studio/api/preview?*', async route => {
      await new Promise(resolve => setTimeout(resolve, 2000));
      await route.fulfill({json:{title:'Delayed video preview',duration:133,uploader:'Test'}});
    });
    await tab.route('**/api/jobs', async route => {
      submissions.push(route.request().postDataJSON());
      await route.fulfill({status:202,json:{id:'a'.repeat(32),token:'test-only-token'}});
    });
    await tab.route('**/api/jobs/'+'a'.repeat(32), route => route.fulfill({json:{
      id:'a'.repeat(32),status:'queued',mode:'recommend',message:'Waiting for test worker',
      created:Date.now()/1000,result:null,progress:null,queue_ahead:0
    }}));
    await tab.goto('http://127.0.0.1:8080');
    await tab.getByRole('button',{name:'Your workspace',exact:false}).waitFor();
    await tab.getByRole('textbox',{name:'Video link'}).fill('https://youtu.be/tKZJ-nTo0TI');
    await tab.getByRole('button',{name:'Analyze & recommend'}).click();
    await tab.waitForURL('**/#analysis',{timeout:15000});
    await tab.getByRole('button',{name:'Stop processing'}).waitFor({timeout:15000});
    if(submissions.length!==1)throw Error('Expected one analysis, got '+submissions.length);
    await tab.getByRole('button',{name:'Settings',exact:true}).click();
    await tab.getByText('You have not registered an email or password.',{exact:false}).waitFor();
    if(errors.length)throw Error(errors.join('; '));
    return {passed:true,checks:['One click during preview submits one analysis','Accurate guest profile','No JavaScript exceptions']};
  } finally {
    await tab.evaluate(() => {
      const saved=JSON.parse(localStorage.getItem('shortlist-projects')||'[]');
      localStorage.setItem('shortlist-projects',JSON.stringify(saved.filter(p=>p.id!=='a'.repeat(32))));
    }).catch(()=>{});
    await tab.close();
  }
}
