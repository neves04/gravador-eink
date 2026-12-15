idf_component_register(
    SRCS "buttons.c"
    INCLUDE_DIRS "include"
    REQUIRES freertos board
    PRIV_REQUIRES esp_driver_gpio esp_timer
)
