# Business Flows: promo-web

**Service:** promo-web (storefront / widget / admin surfaces)  
**Automation repo:** `promotions-client`  
**Related automation:** `promotions-automation-suite` for full regression

---

## Core Flows

### Flow 1: Widget impression / registration

**Package:** `model/type/widgetServ/`  
**APIs:** WidgetRequest, RegisterImpressionRequest, WidgetImpressionsRequest

### Flow 2: Widget admin configuration

**Package:** `model/type/widgetAdmin/`  
**APIs:** WidgetCategories, WidgetNamespace, UpdateBannerRequest

### Flow 3: Promo lookup (storefront)

**Package:** `model/type/promolookup/`  
**APIs:** ScratchcardSummaryRequest, RedemptionDetailsRequest

---

## Service hosts (staging)

See `ServiceUri.java` for storefront-admin, storefront-consumer, widget-admin, and widget-serv base URLs.
