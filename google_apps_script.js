/**
 * Google Apps Script Webhook for Bark Leads Enrichment + Team Siren Broadcast
 *
 * Instructions:
 * 1. In your Google Sheet, open Extensions -> Apps Script.
 * 2. Delete everything and paste this code.
 * 3. Click Save (Disk icon).
 * 4. (First time only) Select 'testSirenBroadcast' in the toolbar dropdown and click Run to authorize external requests.
 * 5. Click Deploy -> Manage deployments -> Click the pencil edit icon -> Change Version to "New version" -> Deploy.
 */

// Must match the ntfy_topic used by BarkLeadSiren.ps1 / lead_siren.py
var NTFY_TOPIC = "bark-leads-siren-9d4e2a7f1c8b3065";

function isBlankOrNullValue(val) {
  if (val === null || val === undefined) {
    return true;
  }
  var cleaned = val.toString().trim().toLowerCase();
  return cleaned === "" || cleaned === "none" || cleaned === "null" || cleaned === "n/a";
}

function broadcastLeadSiren(data) {
  if (!NTFY_TOPIC) {
    return false;
  }
  try {
    var parts = [];
    if (data.matched_business_name) {
      parts.push(data.matched_business_name);
    }
    if (data.city) {
      parts.push(data.city);
    }
    if (data.lead_category) {
      parts.push("(" + data.lead_category + ")");
    }
    var summary = parts.length > 0 ? parts.join(" - ") : "New verified Bark lead added to Google Sheet";

    var resp = UrlFetchApp.fetch("https://ntfy.sh", {
      method: "post",
      contentType: "application/json",
      payload: JSON.stringify({
        topic: NTFY_TOPIC,
        title: "NEW BARK LEAD",
        message: summary,
        priority: 5,
        tags: ["rotating_light"]
      }),
      muteHttpExceptions: true
    });
    var code = resp.getResponseCode();
    return code >= 200 && code < 300;
  } catch (notifyErr) {
    Logger.log("broadcastLeadSiren error: " + notifyErr);
    return false;
  }
}

/**
 * Run this once from Extensions -> Apps Script to grant external request permission
 * and verify that all listening team computers ring.
 */
function testSirenBroadcast() {
  var ok = broadcastLeadSiren({
    matched_business_name: "Test Business Ltd",
    city: "London",
    lead_category: "Web Design"
  });
  Logger.log("testSirenBroadcast sent: " + ok);
}

function buildFieldMap(data) {
  return {
    "timestamp": data.timestamp || new Date().toISOString().slice(0, 16).replace('T', ' '),
    "lead by": "",
    "person name & role": data.person_and_role || "",
    "matched business": data.matched_business_name || "",
    "track": data.discovery_track || "established_business",
    "direct / primary email": data.primary_email || "",
    "direct / primary phone": data.primary_phone || "",
    "best outreach channel": (data.best_outreach_channel || "bark_only") + (data.best_outreach_target ? " (" + data.best_outreach_target + ")" : ""),
    "client requirement / description": data.client_description || "",
    "category & budget": (data.lead_category || "") + (data.budget ? " (" + data.budget + ")" : ""),
    "location": data.city || "",
    "official website": data.official_website || "",
    "linkedin profile": data.linkedin_url || "",
    "instagram": data.instagram_url || "",
    "facebook": data.facebook_url || "",
    "other social / profiles": data.other_socials || "",
    "confidence & status": (data.confidence_score ? data.confidence_score + "%" : "") + (data.qualification_status ? " - " + data.qualification_status : ""),
    "verification reasoning": data.reasoning || ""
  };
}

function buildRowForSheetHeaders(sheet, data) {
  var lastCol = Math.max(sheet.getLastColumn(), 1);
  var rawHeaders = sheet.getRange(1, 1, 1, lastCol).getValues()[0];

  // Trim trailing empty columns so extra blank columns aren't appended
  var endIdx = rawHeaders.length - 1;
  while (endIdx >= 0 && rawHeaders[endIdx].toString().trim() === "") {
    endIdx--;
  }

  var fieldMap = buildFieldMap(data);
  var row = [];
  for (var i = 0; i <= endIdx; i++) {
    var key = rawHeaders[i].toString().trim().toLowerCase();
    row.push(Object.prototype.hasOwnProperty.call(fieldMap, key) ? fieldMap[key] : "");
  }
  return row;
}

function doPost(e) {
  try {
    var ss = SpreadsheetApp.getActiveSpreadsheet();
    var sheet = ss.getSheetByName("barkleads");
    if (!sheet) {
      sheet = ss.insertSheet("barkleads");
    }

    // Ensure headers exist on Row 1
    setupHeadersIfMissing(sheet);

    var data = JSON.parse(e.postData.contents);

    // Do not add leads without a matched business
    if (isBlankOrNullValue(data.matched_business_name)) {
      return ContentService.createTextOutput(JSON.stringify({ status: "skipped", reason: "missing_matched_business" }))
        .setMimeType(ContentService.MimeType.JSON);
    }

    // Map values dynamically to Row 1 header names (leaves "Lead by" & custom columns empty)
    var row = buildRowForSheetHeaders(sheet, data);

    sheet.appendRow(row);
    var sirenSent = broadcastLeadSiren(data);

    return ContentService.createTextOutput(JSON.stringify({ status: "success", siren_sent: sirenSent }))
      .setMimeType(ContentService.MimeType.JSON);
  } catch (err) {
    return ContentService.createTextOutput(JSON.stringify({ status: "error", message: err.toString() }))
      .setMimeType(ContentService.MimeType.JSON);
  }
}

function setupHeadersIfMissing(sheet) {
  if (sheet.getLastRow() === 0) {
    setupSheetHeaders();
  }
}

function setupSheetHeaders() {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var sheet = ss.getSheetByName("barkleads");
  if (!sheet) {
    sheet = ss.insertSheet("barkleads");
  }

  var headers = [
    "Timestamp",
    "Lead by",
    "Person Name & Role",
    "Matched Business",
    "Direct / Primary Email",
    "Direct / Primary Phone",
    "Client Requirement / Description",
    "Category & Budget",
    "Location",
    "Official Website",
    "LinkedIn Profile",
    "Instagram",
    "Facebook",
    "Other Social / Profiles",
    "Confidence & Status",
    "Verification Reasoning"
  ];

  // Insert at row 1
  sheet.insertRowsBefore(1, 1);
  var headerRange = sheet.getRange(1, 1, 1, headers.length);
  headerRange.setValues([headers]);
  headerRange.setFontWeight("bold");
  headerRange.setBackground("#1a73e8");
  headerRange.setFontColor("#ffffff");
  headerRange.setHorizontalAlignment("center");
  sheet.setFrozenRows(1);
}
