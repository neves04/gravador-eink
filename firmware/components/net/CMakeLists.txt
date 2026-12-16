idf_component_register(
    SRCS "netcfg.c" "wifi.c" "sync_http.c"
    INCLUDE_DIRS "include"
    PRIV_REQUIRES nvs_flash esp_wifi esp_netif esp_event esp_http_client mbedtls json app_update
)
