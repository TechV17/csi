const { chromium } = require('playwright');
const path = require('path');
const fs = require('fs');

async function run() {
  console.log("Launching headless browser...");
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({
    viewport: { width: 1280, height: 800 }
  });
  const page = await context.newPage();

  // Redirect console logs from browser to terminal
  page.on('console', msg => console.log('BROWSER LOG:', msg.text()));
  page.on('pageerror', err => console.error('BROWSER RUNTIME ERROR:', err));

  try {
    const screenshotDir = 'C:/Users/N.S. ASHMITA/.gemini/antigravity/brain/73bc3196-48f5-498b-8d33-ae6ccea54f7f';
    
    // 1. Initial Load
    console.log("Navigating to http://localhost:3000...");
    await page.goto('http://localhost:3000');
    await page.waitForTimeout(3000);

    // Verify Title
    const title = await page.title();
    console.log(`Page title verified: "${title}"`);
    if (title !== "CSI // Security Operations") {
      throw new Error(`Unexpected page title: ${title}`);
    }

    // Verify Header information
    const headerText = await page.innerText('header');
    console.log("Header text verified:", headerText.replace(/\n/g, ' | '));

    // Capture initial live state
    console.log("Taking screenshot of live dashboard...");
    await page.screenshot({ path: path.join(screenshotDir, 'dashboard_live.png') });

    // 2. Trigger Beat 1 (Normal Swap)
    console.log("Clicking trigger for Scenario 1 (EXECUTE)...");
    await page.click('text="Normal Swaps (EXECUTE)"');
    await page.waitForTimeout(2000);

    // 3. Trigger Beat 2 (Constrain)
    console.log("Clicking trigger for Scenario 2 (CONSTRAIN)...");
    await page.click('text="High Risk Pool (CONSTRAIN)"');
    await page.waitForTimeout(2000);
    console.log("Taking screenshot of CONSTRAIN state...");
    await page.screenshot({ path: path.join(screenshotDir, 'dashboard_constrain.png') });

    // 4. Trigger Beat 3 (Verify)
    console.log("Clicking trigger for Scenario 3 (VERIFY)...");
    await page.click('text="Untrusted Payee (VERIFY)"');
    await page.waitForTimeout(2000);
    console.log("Taking screenshot of VERIFY state...");
    await page.screenshot({ path: path.join(screenshotDir, 'dashboard_verify.png') });

    // Click to expand the newest event card to check VERIFY button stubs
    // Click on the title panel or caret to toggle collapse
    console.log("Checking for Approve/Deny buttons in VERIFY state...");
    await page.waitForTimeout(500);
    const approveBtnText = await page.innerText('text="Approve"');
    console.log("Found interactive approve override button:", approveBtnText);

    // 5. Trigger Beat 4 (Block & Escalate)
    console.log("Clicking trigger for Scenario 4 (BLOCK+ESCALATE)...");
    await page.click('text="Injection Attack (BLOCK)"');
    await page.waitForTimeout(2500);

    // Verify mock complaint reference is visible on page
    console.log("Checking for generated complaint reference...");
    const complaintText = await page.innerText('body');
    console.log("Complaints list panel text contains MOCK-REF- check: ", complaintText.includes("MOCK-REF-"));
    if (!complaintText.includes("MOCK-REF-")) {
      throw new Error("Failed to find generated complaint reference code on page");
    }

    // Capture Blocked state
    console.log("Taking screenshot of blocked dashboard state...");
    await page.screenshot({ path: path.join(screenshotDir, 'dashboard_blocked.png') });

    // 6. Verify Mobile Viewport
    console.log("Resizing viewport to mobile size (375x667)...");
    await page.setViewportSize({ width: 375, height: 667 });
    await page.waitForTimeout(2000);

    console.log("Taking screenshot of mobile layout...");
    await page.screenshot({ path: path.join(screenshotDir, 'dashboard_mobile.png') });

    // Restore viewport size
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.waitForTimeout(500);

    console.log("Browser steps completed successfully.");
  } catch (error) {
    console.error("E2E Test Failed:", error);
    process.exit(1);
  } finally {
    await browser.close();
  }
}

run();

