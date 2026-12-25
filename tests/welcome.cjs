// Exercise the workflow's actual JS with local fixtures and no GitHub writes.
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const script = readFileSync('.github/workflows/welcome.yml', 'utf8').split('script: |')[1];
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
const run = new AsyncFunction('context', 'github', script);

(async () => {
  for (const type of ['issue', 'pull_request']) {
    const comments = [];
    const item = {
      user: { login: 'test', type: 'User' },
      head: { sha: '123', repo: { id: 1 } },
      number: 23,
      author_association: 'FIRST_TIME_CONTRIBUTOR',
    };
    const workflow_run = {
      head_sha: '123', head_branch: 'topic',
      head_repository: { owner: { login: 'test' }, id: 1 },
    };
    const payload = type === 'issue' ? { issue: item } : { workflow_run };
    const context = { payload, repo: { owner: 'example', repo: 'project' } };
    const rest = {
      pulls: { list: async () => ({ data: [item] }) },
      search: { issuesAndPullRequests: async () => ({ data: { items: [item] } }) },
      issues: {
        listComments: async () => ({ data: comments }),
        createComment: async args => comments.push(args),
      },
    };
    if (type === 'pull_request') {
      workflow_run.head_sha = 'outdated';
      await run(context, { rest });
      assert.equal(comments.length, 0);
      workflow_run.head_sha = '123';
    }
    await run(context, { rest });
    await run(context, { rest });
    assert.equal(comments.length, 1);
    assert.match(comments[0].body, type === 'issue' ? /opening an issue/ : /contributing/);
  }
})();
