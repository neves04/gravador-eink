idf_component_register(
    SRCS "storage.c" "recq.c" "wavfile.c"
    INCLUDE_DIRS "include"
    REQUIRES board
    PRIV_REQUIRES fatfs sdmmc esp_driver_sdmmc wear_levelling nvs_flash
)
