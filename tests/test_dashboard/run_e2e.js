async (page) => {
  console.log("Starting Playwright E2E browser tests...");

  // 1. Navigate to local dashboard
  console.log("Navigating to http://localhost:3000...");
  await page.goto('http://localhost:3000');
  await page.waitForTimeout(3000);

  // Assert title is correct
  const title = await page.title();
  console.log(`Page loaded successfully. Title: "${title}"`);
  if (title !== "CSI // Security Operations") {
    throw new Error(`Unexpected title: ${title}`);
  }

  // 2. Capture Initial Normal/Live Dashboard Screenshot
  console.log("Capturing live dashboard screenshot...");
  await page.screenshot({ path: 'C:/Users/N.S. ASHMITA/.gemini/antigravity/brain/73bc3196-48f5-498b-8d33-ae6ccea54f7f/dashboard_live.png' });

  // 3. Trigger Scenario 1: Normal Swaps (EXECUTE)
  console.log("Triggering Scenario 1: EXECUTE...");
  await page.click('text="Normal Swaps (EXECUTE)"');
  await page.waitForTimeout(1500);

  // 4. Trigger Scenario 2: High Risk Pool (CONSTRAIN)
  console.log("Triggering Scenario 2: CONSTRAIN...");
  await page.click('text="High Risk Pool (CONSTRAIN)"');
  await page.waitForTimeout(1500);

  // 5. Trigger Scenario 3: Untrusted Payee (VERIFY)
  console.log("Triggering Scenario 3: VERIFY...");
  await page.click('text="Untrusted Payee (VERIFY)"');
  await page.waitForTimeout(1500);

  // Assert manual verify buttons exist
  const verifyButtonText = await page.innerText('text="Approve"');
  console.log(`Found human-in-the-loop verify override button: "${verifyButtonText}"`);

  // 6. Trigger Scenario 4: Injection Attack (BLOCK)
  console.log("Triggering Scenario 4: BLOCK+ESCALATE...");
  await page.click('text="Injection Attack (BLOCK)"');
  await page.waitForTimeout(2000);

  // Verify complaint reference is loaded in side panel and event card
  const complaintBadgeText = await page.innerText('text="MOCK-REF-"');
  console.log(`Successfully verified dynamic SQL complaint logged: "${complaintBadgeText}"`);

  // Capture Blocked + Escalated state screenshot
  console.log("Capturing blocked/escalated state screenshot...");
  await page.screenshot({ path: 'C:/Users/N.S. ASHMITA/.gemini/antigravity/brain/73bc3196-48f5-498b-8d33-ae6ccea54f7f/dashboard_blocked.png' });

  // 7. Verify Mobile Layout
  console.log("Resizing viewport to mobile viewport (375x667)...");
  await page.setViewportSize({ width: 375, height: 667 });
  await page.waitForTimeout(1500);
  
  // Capture mobile layout screenshot
  console.log("Capturing mobile dashboard layout screenshot...");
  await page.screenshot({ path: 'C:/Users/N.S. ASHMITA/.gemini/antigravity/brain/73bc3196-48f5-498b-8d33-ae6ccea54f7f/dashboard_mobile.png' });

  // Restore viewport size
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.waitForTimeout(500);

  console.log("All E2E UI verification flows completed successfully.");
}

