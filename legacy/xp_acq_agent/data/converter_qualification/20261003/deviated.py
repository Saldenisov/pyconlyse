from __future__ import annotations
from typing import Any, NamedTuple
from lvkit.positional_cluster import replace_fields

class Var2SupEcartLuEcrVdéviéeResult(NamedTuple):
    voie_déviée_out: tuple

def var_2_sup_ecart_lu_ecr_vdéviée(ecart_lu__écrit_: float=0.5, voie_déviée_in: tuple=None) -> Var2SupEcartLuEcrVdéviéeResult:
    local_5285 = voie_déviée_in
    difference = voie_déviée_in[0][5] - voie_déviée_in[0][6]
    difference_3460 = voie_déviée_in[1][5] - voie_déviée_in[1][6]
    difference_3545 = voie_déviée_in[2][5] - voie_déviée_in[2][6]
    difference_3571 = voie_déviée_in[3][5] - voie_déviée_in[3][6]
    difference_3592 = voie_déviée_in[4][5] - voie_déviée_in[4][6]
    difference_3659 = voie_déviée_in[5][5] - voie_déviée_in[5][6]
    difference_3678 = voie_déviée_in[6][5] - voie_déviée_in[6][6]
    difference_3697 = voie_déviée_in[7][5] - voie_déviée_in[7][6]
    difference_3728 = voie_déviée_in[8][5] - voie_déviée_in[8][6]
    abs_x = abs(difference)
    abs_x_3478 = abs(difference_3460)
    abs_x_3563 = abs(difference_3545)
    abs_x_3582 = abs(difference_3571)
    abs_x_3651 = abs(difference_3592)
    abs_x_3670 = abs(difference_3659)
    abs_x_3689 = abs(difference_3678)
    abs_x_3708 = abs(difference_3697)
    abs_x_3815 = abs(difference_3728)
    cluster = replace_fields(local_5285, (((0, 2), abs_x > ecart_lu__écrit_), ((1, 2), abs_x_3478 > ecart_lu__écrit_), ((2, 2), abs_x_3563 > ecart_lu__écrit_), ((3, 2), abs_x_3582 > ecart_lu__écrit_), ((4, 2), abs_x_3651 > ecart_lu__écrit_), ((5, 2), abs_x_3670 > ecart_lu__écrit_), ((6, 2), abs_x_3689 > ecart_lu__écrit_), ((7, 2), abs_x_3708 > ecart_lu__écrit_), ((8, 2), abs_x_3815 > ecart_lu__écrit_)))
    local_5285 = cluster
    return Var2SupEcartLuEcrVdéviéeResult(voie_déviée_out=local_5285)
