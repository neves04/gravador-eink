idf_component_register(
    SRCS "epd.c" "gfx.c" "fonts.c"
    INCLUDE_DIRS "include"
    PRIV_INCLUDE_DIRS "."
    REQUIRES board
    PRIV_REQUIRES esp_driver_spi esp_driver_gpio
)
