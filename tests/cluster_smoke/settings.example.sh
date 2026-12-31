# Copy to settings.sh and edit the two completed-file paths before preparing.
RUN_NAME=run_01
LAYERS_FILE=/home/SB5/ocean_downscaling_products_layers/REPLACE_WITH_COMPLETED_FILE.nc
PELAGIC_FILE=/home/SB5/ocean_downscaling_products_pelagic/REPLACE_WITH_COMPLETED_FILE.nc
# Existing exporter Python dependency, not a new Python controller.
EXPORT_PYTHON="${HOME}/venvs/parquet_export/bin/python"
# CDO indices are one-based: first_x,last_x,first_y,last_y.
# Choose a known wet 32x32 (or smaller) patch for each completed 2D input.
LAYERS_BOX=1,32,1,32
PELAGIC_BOX=1,32,1,32
