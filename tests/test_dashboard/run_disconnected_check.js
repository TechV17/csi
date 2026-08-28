const { chromium } = require('playwright');
const path = require('path');

async function run() {
  console.log("Launching browser for disconnected state verification...");
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage();

  try {
    const screenshotDir = 'C:/Users/N.S. ASHMITA/.gemini/antigravity/brain/73bc3196-48f5-498b-8d33-ae6ccea54f7f';
    
    console.log("Navigating to http://localhost:3000 (with mocked event stream offline)...");
    // Mock offline state by aborting the Server-Sent Events stream connection
    await page.route('**/events', route => route.abort());
    await page.goto('http://localhost:3000');
    await page.waitForTimeout(3000);

    // Assert warning banner exists
    const warningText = await page.innerText('main');
    console.log("Main feed panel content check:", warningText.replace(/\n/g, ' | '));
    if (!warningText.includes("CRITICAL WARNING")) {
      throw new Error("Failed to find 'CRITICAL WARNING' banner in main page area");
    }
    console.log("Successfully verified connection warning banner is rendered.");

    // Capture disconnected state screenshot
    console.log("Taking screenshot of disconnected dashboard state...");
    await page.screenshot({ path: path.join(screenshotDir, 'dashboard_disconnected.png') });

    console.log("Disconnected state E2E validation completed successfully.");
  } catch (error) {
    console.error("Disconnected E2E check failed:", error);
    process.exit(1);
  } finally {
    await browser.close();
  }
}

run();

