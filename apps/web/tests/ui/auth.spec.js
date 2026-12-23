const { test, expect } = require("@playwright/test");

test.beforeEach(async ({ page }) => {
  let signedIn = false;
  await page.route("**/api/runtime-config", (route) => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify({ apiBaseUrl: "http://127.0.0.1:8100" }),
  }));
  await page.route("http://127.0.0.1:8100/auth/me", (route) => route.fulfill({
    status: signedIn ? 200 : 401,
    contentType: "application/json",
    body: signedIn
      ? JSON.stringify({ user_id: "11111111-1111-4111-8111-111111111111", email: "analyst@example.test", display_name: "Synthetic Analyst" })
      : JSON.stringify({ detail: "Authentication required" }),
  }));
  await page.route("http://127.0.0.1:8100/auth/login", async (route) => {
    const payload = route.request().postDataJSON();
    if (payload.password !== "correct synthetic password") {
      return route.fulfill({ status: 401, contentType: "application/json", body: JSON.stringify({ detail: "Email or password is incorrect." }) });
    }
    signedIn = true;
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ user_id: "11111111-1111-4111-8111-111111111111", email: payload.email, display_name: "Synthetic Analyst" }) });
  });
  await page.route("http://127.0.0.1:8100/auth/logout", async (route) => {
    signedIn = false;
    await route.fulfill({ status: 204, body: "" });
  });
});

test("login reports a generic error and success enables logout", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await page.getByLabel("Email").fill("analyst@example.test");
  await page.getByLabel("Password").fill("wrong synthetic password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText("Email or password is incorrect.")).toBeVisible();

  await page.getByLabel("Password").fill("correct synthetic password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Signed in as Synthetic Analyst" })).toBeVisible();
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
});

test("service outage is visible and the form remains usable", async ({ page }) => {
  await page.route("**/api/runtime-config", (route) => route.fulfill({ status: 503, contentType: "application/json", body: "{}" }));
  await page.goto("/");
  await expect(page.getByText("Authentication service is unavailable.")).toBeVisible();
  await expect(page.getByLabel("Email")).toBeVisible();
});

test("protected app routes redirect anonymous browsers while sign-in stays public", async ({ page }) => {
  const response = await page.goto("/app/private-report");
  expect(response.status()).toBe(200);
  await expect(page).toHaveURL(/\/\?next=/);
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();

  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
});

test("MFA requires verification before showing the signed-in account", async ({ page }) => {
  const token = "synthetic-challenge-token-for-browser-testing";
  await page.route("**/auth/login", route => route.fulfill({
    json: { mfa_required: true, challenge_token: token, expires_at: "2099-01-01T00:00:00Z" },
  }));
  await page.route("**/auth/mfa/verify", async route => {
    const payload = route.request().postDataJSON();
    expect(payload.challenge_token).toBe(token);
    if (payload.code !== "012345") return route.fulfill({ status: 401, json: {} });
    const user = { display_name: "MFA Analyst", email: "mfa@example.test" };
    await page.route("**/auth/me", request => request.fulfill({ json: user }));
    await route.fulfill({ json: user });
  });
  await page.goto("/");
  await page.getByLabel("Email").fill("mfa@example.test");
  await page.getByLabel("Password").fill("synthetic");
  await page.getByRole("button", { name: "Sign in" }).click();
  const code = page.getByLabel("Authenticator code");
  await code.fill("111111");
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page.getByText(/Code invalid or expired/)).toBeVisible();
  await expect(page.getByText(/Signed in as/)).toHaveCount(0);
  await code.fill("012345");
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page.getByText(/Signed in as MFA Analyst/)).toBeVisible();
});

test("keyboard-only login has visible focus and text feedback", async ({page}) => {
  await page.goto("/");
  const submit = page.getByRole("button", { name: "Sign in", exact: true });
  await expect(submit).toBeEnabled();
  await page.keyboard.press("Tab");
  const email = page.getByLabel("Email");
  await expect(email).toBeFocused();
  await expect(email).toHaveCSS("outline-style","solid");
  await page.keyboard.type("analyst@example.test");
  await page.keyboard.press("Tab");
  await expect(page.getByLabel("Password")).toBeFocused();
  await page.keyboard.type("wrong");
  await page.keyboard.press("Tab");
  await expect(submit).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByText("Email or password is incorrect.")).toBeVisible();
  await expect(submit).toBeFocused();
});

test("service outage and recovery keep unrelated dashboard content", async ({page}) => {
  let ollama = "available";
  await page.route("**/dashboard/summary", route => route.fulfill({json:{
    observed_at:new Date().toISOString(), runs:{completed:3}, market:{freshness:"unknown"},
    services:{postgresql:"available",ollama},
  }}));
  await page.route("**/jobs?*", route => route.fulfill({json:[]}));
  await page.goto("/");
  await page.getByLabel("Email").fill("analyst@example.test");
  await page.getByLabel("Password").fill("correct synthetic password");
  await page.getByRole("button", { name: "Sign in" }).click();
  const model = page.locator("article").filter({hasText:"Ollama"});
  await expect(model.locator("strong")).toHaveText("available");
  for (const state of ["unavailable","available"]) {
    ollama = state;
    await page.getByRole("button", {name:"Refresh"}).click();
    await expect(model.locator("strong")).toHaveText(state);
    await expect(page.getByText("unknown",{exact:true})).toBeVisible();
    await expect(page.getByText("3",{exact:true})).toBeVisible();
  }
});

test("pending activity refreshes within five seconds and shows final status", async ({page}) => {
  let state = "running";
  await page.route("**/dashboard/summary", route => route.fulfill({json:{
    observed_at:new Date().toISOString(), runs:{}, market:{freshness:"unknown"},
    services:{postgresql:"available",ollama:"available"},
  }}));
  await page.route("**/jobs?*", route => route.fulfill({json:[
    {job_id:"synthetic",run_id:"run",status:state,created_at:new Date().toISOString()},
  ]}));
  await page.goto("/");
  await page.getByLabel("Email").fill("analyst@example.test");
  await page.getByLabel("Password").fill("correct synthetic password");
  await page.getByRole("button", {name:"Sign in"}).click();
  await expect(page.getByText("running",{exact:true})).toBeVisible();
  state = "completed";
  await expect(page.getByText("completed",{exact:true})).toBeVisible({timeout:5000});
});

test("semantic indexing controls recover a cancelled job and show publication",async({page})=>{
  let state="queued";
  await page.route("**/api/v1/**",route=>{
    const path=new URL(route.request().url()).pathname;
    const job=()=>({status:state,done:state==="completed"?40:4,total:40,job_id:"abc",version_id:"v1"});
    let json=[];
    if(path.endsWith("/workspaces"))json=[{workspace_id:"w",name:"Team",slug:"team"}];
    if(path.endsWith("/documents"))json=[{title:"Sample",document_id:"d",document_version_id:"v1",version_number:1,indexing:job()}];
    if(path.endsWith("/capabilities"))json={semantic:true};
    if(path.endsWith("/cancel"))state="cancelled";
    if(path.endsWith("/retry-processing"))state="completed";
    if(path.endsWith("/index-jobs"))json=[job()];
    if(path.endsWith("/summary"))return route.fulfill({status:503,json:{}});
    return route.fulfill({json});
  });
  await page.goto("/");
  await page.getByLabel("Email").fill("analyst@example.test");
  await page.getByLabel("Password").fill("correct synthetic password");
  await page.getByRole("button",{name:"Sign in"}).click();
  await page.getByRole("button",{name:"Documents",exact:true}).click();
  await expect(page.getByText(/4 of 40 excerpts/)).toBeVisible();
  await page.getByRole("button",{name:"Cancel indexing"}).click();
  await page.getByRole("button",{name:"Retry indexing"}).click();
  await expect(page.getByText(/completed · 40 of 40/)).toBeVisible();
});
